"""Captions from Dami Studio's YouTube transcript scraper, run synchronously on Apify.

One POST starts a run and returns its dataset. Every transcript costs money, so the call carries
``maxTotalChargeUsd`` and the caller decides whether this source is listed at all. Actor input and
output: https://apify.com/dami_studio/youtube-transcript-bulk-scraper
"""

from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from http import HTTPStatus
from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr, TypeAdapter, ValidationError
from pydantic.alias_generators import to_camel

from trellis_core.json_types import JsonObject
from trellis_core.logs import get_logger
from trellis_video_transcript.constants import (
    DAMI_BEARER_PREFIX,
    DAMI_DIAGNOSTIC_RECORD,
    DAMI_READ_MARGIN_S,
    DAMI_RUN_URL,
    DAMI_TRANSCRIPT_RECORD,
    WATCH_URL_TEMPLATE,
)
from trellis_video_transcript.errors import CaptionsRefusedError, SourceUnavailableError
from trellis_video_transcript.model import Captions, FailureCode, TrackKind, TranscriptRequest
from trellis_video_transcript.sources.segments import (
    TimedText,
    base_language,
    bound_segments,
    names_a_language,
)

_log = get_logger(__name__)


class _ErrorCode(StrEnum):
    NO_RESULTS = "NO_RESULTS"
    NOT_FOUND = "NOT_FOUND"
    AGE_RESTRICTED = "AGE_RESTRICTED"
    BAD_INPUT = "BAD_INPUT"
    RATE_LIMITED = "RATE_LIMITED"
    SERVER_ERROR = "SERVER_ERROR"
    NOT_SERVED = "NOT_SERVED"
    NOT_REACHED = "NOT_REACHED"
    NETWORK = "NETWORK"
    TIMEOUT = "TIMEOUT"
    TIME_BUDGET = "TIME_BUDGET"
    UNEXPECTED_ERROR = "UNEXPECTED_ERROR"


# Other diagnostics (RATE_LIMITED, SERVER_ERROR, TIMEOUT, ...) say the actor could not look, not that
# the video has no captions, so they fall through to "unavailable".
_DIAGNOSTIC_REFUSALS: Final[dict[str, FailureCode]] = {
    _ErrorCode.NO_RESULTS: FailureCode.NO_CAPTIONS,
    _ErrorCode.NOT_FOUND: FailureCode.VIDEO_UNAVAILABLE,
    _ErrorCode.AGE_RESTRICTED: FailureCode.LOGIN_REQUIRED,
}
# Apify answers 429 for its own rate limit, which clears quickly.
_RATE_LIMIT_REST: Final = timedelta(minutes=1)
# A rejected token or a used-up prepaid credit does not heal on its own; probe once an hour.
_ACCOUNT_REST: Final = timedelta(hours=1)
_REJECTED_KEY_STATUSES: Final = frozenset({HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN})
_DIAGNOSTIC_CODES: Final[dict[str, FailureCode]] = {
    _ErrorCode.RATE_LIMITED: FailureCode.RATE_LIMITED,
    _ErrorCode.TIMEOUT: FailureCode.TIMEOUT,
    _ErrorCode.TIME_BUDGET: FailureCode.TIMEOUT,
}
_OK_STATUSES: Final = frozenset({HTTPStatus.OK, HTTPStatus.CREATED})


class _Line(BaseModel):
    model_config = ConfigDict(extra="ignore")
    start: float
    duration: float
    text: str


class _Row(BaseModel):
    model_config = ConfigDict(extra="ignore", alias_generator=to_camel, populate_by_name=True)
    record_type: str | None = None
    error_code: str | None = None
    language: str | None = None
    is_auto_generated: bool | None = None
    segment_count: int | None = None
    segments: list[_Line] | None = None


_ROWS: Final[TypeAdapter[list[_Row]]] = TypeAdapter(list[_Row])


@dataclass(frozen=True)
class _Transcript:
    language: str
    is_auto_generated: bool
    segments: list[_Line]


def _unavailable(
    reason: str,
    rest: timedelta | None = None,
    code: FailureCode = FailureCode.UPSTREAM_ERROR,
    *,
    key_rejected: bool = False,
) -> SourceUnavailableError:
    return SourceUnavailableError(code, reason, rest, key_rejected=key_rejected)


class DamiCaptionSource:
    def __init__(
        self, token: SecretStr, timeout_s: int, max_charge_usd: float, max_segments: int
    ) -> None:
        self._timeout_s = timeout_s
        self._max_charge_usd = max_charge_usd
        self._max_segments = max_segments
        # The token travels only in this header, never in the URL, so it cannot reach a log line.
        self._client = httpx.Client(
            timeout=timeout_s + DAMI_READ_MARGIN_S,
            headers={"Authorization": f"{DAMI_BEARER_PREFIX} {token.get_secret_value()}"},
        )

    def close(self) -> None:
        self._client.close()

    def fetch(self, request: TranscriptRequest) -> Captions:
        language = base_language(request.language)
        body: JsonObject = {
            "videoUrls": [WATCH_URL_TEMPLATE.format(video_id=request.video_id)],
            "maxItems": 1,
            "languages": [language],
            "includeSegments": True,
        }
        params = {"timeout": self._timeout_s, "maxTotalChargeUsd": self._max_charge_usd}
        try:
            response = self._client.post(DAMI_RUN_URL, params=params, json=body)
        except httpx.TimeoutException as exc:
            raise _unavailable(type(exc).__name__, code=FailureCode.TIMEOUT) from exc
        except httpx.HTTPError as exc:
            # str(exc) can quote the request URL; only the class name is safe to report.
            raise _unavailable(type(exc).__name__) from exc
        rows = self._rows(response)
        transcript = self._transcript(rows)
        return self._captions(request, transcript)

    @staticmethod
    def _rows(response: httpx.Response) -> list[_Row]:
        status = response.status_code
        if status not in _OK_STATUSES:
            reason = f"HTTP {int(status)}"
            if status in _REJECTED_KEY_STATUSES:
                _log.warning("dami caption key refused", http_status=int(status))
                raise _unavailable(reason, key_rejected=True)
            if status == HTTPStatus.TOO_MANY_REQUESTS:
                raise _unavailable(reason, _RATE_LIMIT_REST, FailureCode.RATE_LIMITED)
            if status == HTTPStatus.REQUEST_TIMEOUT:
                raise _unavailable(reason, code=FailureCode.TIMEOUT)
            if status == HTTPStatus.PAYMENT_REQUIRED:
                _log.warning("dami caption account refused", http_status=int(status))
                raise _unavailable(reason, _ACCOUNT_REST)
            raise _unavailable(reason)
        try:
            return _ROWS.validate_json(response.content)
        except ValidationError as exc:
            raise _unavailable("unexpected response shape") from exc

    @staticmethod
    def _transcript(rows: list[_Row]) -> _Transcript:
        for row in rows:
            if row.record_type != DAMI_TRANSCRIPT_RECORD:
                continue
            if (
                row.language is None
                or row.is_auto_generated is None
                or row.segment_count is None
                or row.segments is None
            ):
                raise _unavailable("unexpected response shape")
            # A partial transcript would teach the learner from a hole, so it is never imported.
            if len(row.segments) != row.segment_count:
                raise _unavailable("incomplete transcript", code=FailureCode.INCOMPLETE)
            return _Transcript(
                language=row.language,
                is_auto_generated=row.is_auto_generated,
                segments=row.segments,
            )
        for row in rows:
            if row.record_type == DAMI_DIAGNOSTIC_RECORD:
                refusal = _DIAGNOSTIC_REFUSALS.get(row.error_code or "")
                if refusal is not None:
                    raise CaptionsRefusedError(refusal)
                known = row.error_code in _ErrorCode
                raise _unavailable(
                    f"diagnostic {row.error_code}" if known else "diagnostic row",
                    code=_DIAGNOSTIC_CODES.get(row.error_code or "", FailureCode.UPSTREAM_ERROR),
                )
        raise _unavailable("no transcript record")

    def _captions(self, request: TranscriptRequest, transcript: _Transcript) -> Captions:
        # ``languages`` is a preference, not a filter: a video without it answers in its own
        # language, which is delivered as such; the run is paid for either way.
        if not names_a_language(transcript.language):
            raise CaptionsRefusedError(FailureCode.LANGUAGE_UNAVAILABLE, (transcript.language,))
        snippets = [TimedText(line.text, line.start, line.duration) for line in transcript.segments]
        segments = bound_segments(snippets, self._max_segments)
        if not segments.kept:
            raise CaptionsRefusedError(FailureCode.NO_CAPTIONS)
        if segments.cut:
            _log.warning("transcript truncated", video_id=request.video_id, kept=len(segments.kept))
        return Captions(
            kind=TrackKind.GENERATED if transcript.is_auto_generated else TrackKind.MANUAL,
            source_language=transcript.language,
            segments=segments.kept,
            translation=None,
        )
