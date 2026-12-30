"""Captions from the hosted caption service Supadata.

YouTube blocks many datacenter addresses, and a phone or tablet browser has no listening mode to
fall back on. The free plan is about 100 requests a month: a used-up quota (or any other trouble
on its side) raises :class:`SourceUnavailableError` and the router moves on to the next source.
API: https://docs.supadata.ai/get-transcript
"""

import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from http import HTTPStatus
from itertools import pairwise
from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from trellis_core.logs import get_logger
from trellis_video_transcript.constants import (
    MS_PER_SECOND,
    SUPADATA_AUTOMATIC_MIN_OVERLAP_SHARE,
    SUPADATA_JOB_URL_TEMPLATE,
    SUPADATA_KEY_HEADER,
    SUPADATA_MODE,
    SUPADATA_POLL_INTERVAL_S,
    SUPADATA_TRANSCRIPT_URL,
    SUPADATA_UPLOADED_MAX_OVERLAP_SHARE,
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


class _JobStatus(StrEnum):
    QUEUED = "queued"
    ACTIVE = "active"
    COMPLETED = "completed"
    FAILED = "failed"


# Answers that settle the request: retrying elsewhere would get the same answer from YouTube.
_REFUSALS: Final[dict[int, FailureCode]] = {
    HTTPStatus.PARTIAL_CONTENT: FailureCode.NO_CAPTIONS,  # "transcript-unavailable"
    HTTPStatus.NOT_FOUND: FailureCode.VIDEO_UNAVAILABLE,
    HTTPStatus.FORBIDDEN: FailureCode.LOGIN_REQUIRED,
}
# "limit-exceeded" answers both the per-second rate limit and used-up credits, with nothing to tell
# them apart, so it pauses the service briefly: one probe an hour costs little, while assuming a
# used-up quota would switch it off for the month after two requests in the same second.
_LIMIT_COOLDOWN: Final = timedelta(hours=1)


class _Line(BaseModel):
    model_config = ConfigDict(extra="ignore")
    text: str
    offset: float
    """Start, in milliseconds."""
    duration: float
    """Length, in milliseconds."""


class _Transcript(BaseModel):
    model_config = ConfigDict(extra="ignore")
    content: list[_Line]
    lang: str


class _Job(BaseModel):
    model_config = ConfigDict(extra="ignore")
    job_id: str = Field(alias="jobId")


class _JobState(BaseModel):
    model_config = ConfigDict(extra="ignore")
    status: _JobStatus
    content: list[_Line] | None = None
    lang: str | None = None


def _unavailable(
    reason: str,
    rest: timedelta | None = None,
    code: FailureCode = FailureCode.UPSTREAM_ERROR,
    *,
    key_rejected: bool = False,
) -> SourceUnavailableError:
    return SourceUnavailableError(code, reason, rest, key_rejected=key_rejected)


def _kind_from_line_overlap(lines: Sequence[_Line]) -> TrackKind | None:
    """``None`` when the timing does not settle whether the track is automatic."""
    ordered = sorted(lines, key=lambda line: line.offset)
    if len(ordered) < 2:
        return None
    overlapping = sum(
        line.offset + line.duration > following.offset for line, following in pairwise(ordered)
    )
    share = overlapping / (len(ordered) - 1)
    if share >= SUPADATA_AUTOMATIC_MIN_OVERLAP_SHARE:
        return TrackKind.GENERATED
    if share <= SUPADATA_UPLOADED_MAX_OVERLAP_SHARE:
        return TrackKind.MANUAL
    return None


def _next_month_start(now: datetime) -> datetime:
    first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return (
        first.replace(year=first.year + 1, month=1)
        if first.month == 12
        else first.replace(month=first.month + 1)
    )


class SupadataCaptionSource:
    def __init__(
        self, api_key: SecretStr, timeout_s: float, job_timeout_s: float, max_segments: int
    ) -> None:
        self._client = httpx.Client(
            timeout=timeout_s, headers={SUPADATA_KEY_HEADER: api_key.get_secret_value()}
        )
        self._job_timeout_s = job_timeout_s
        self._max_segments = max_segments

    def close(self) -> None:
        self._client.close()

    def fetch(self, request: TranscriptRequest) -> Captions:
        """Raises :class:`CaptionsRefusedError` (settled) or :class:`SourceUnavailableError` (next source)."""
        params = {
            "url": WATCH_URL_TEMPLATE.format(video_id=request.video_id),
            "lang": base_language(request.language),
            "mode": SUPADATA_MODE,
        }
        try:
            response = self._client.get(SUPADATA_TRANSCRIPT_URL, params=params)
            transcript = self._transcript(response)
        except httpx.TimeoutException as exc:
            raise _unavailable(type(exc).__name__, code=FailureCode.TIMEOUT) from exc
        except httpx.HTTPError as exc:
            raise _unavailable(type(exc).__name__) from exc
        except ValidationError as exc:
            raise _unavailable("unexpected response shape") from exc
        return self._captions(request, transcript)

    def _transcript(self, response: httpx.Response) -> _Transcript:
        status = response.status_code
        if status == HTTPStatus.OK:
            return _Transcript.model_validate_json(response.content)
        if status == HTTPStatus.ACCEPTED:
            return self._await_job(_Job.model_validate_json(response.content).job_id)
        refusal = _REFUSALS.get(status)
        if refusal is not None:
            raise CaptionsRefusedError(refusal)
        rest: timedelta | None = None
        if status == HTTPStatus.UNAUTHORIZED:
            _log.warning("hosted caption key refused")
            raise _unavailable(f"HTTP {status}", key_rejected=True)
        code = FailureCode.UPSTREAM_ERROR
        if status == HTTPStatus.TOO_MANY_REQUESTS:
            code = FailureCode.RATE_LIMITED
            rest = _LIMIT_COOLDOWN
            _log.warning("hosted caption limit reached", rest_s=int(rest.total_seconds()))
        elif status == HTTPStatus.PAYMENT_REQUIRED:
            # Plan or payment trouble lasts until the plan changes. The real reset follows the
            # subscription date, not the calendar month; the next UTC month is a close guess.
            now = datetime.now(UTC)
            rest = _next_month_start(now) - now
            _log.warning("hosted caption plan refused", rest_s=int(rest.total_seconds()))
        raise _unavailable(f"HTTP {status}", rest, code)

    def _await_job(self, job_id: str) -> _Transcript:
        deadline = time.monotonic() + self._job_timeout_s
        url = SUPADATA_JOB_URL_TEMPLATE.format(job_id=job_id)
        while time.monotonic() < deadline:
            time.sleep(SUPADATA_POLL_INTERVAL_S)
            response = self._client.get(url)
            if response.status_code != HTTPStatus.OK:
                raise _unavailable(f"job HTTP {response.status_code}")
            state = _JobState.model_validate_json(response.content)
            if state.status is _JobStatus.COMPLETED and state.content is not None and state.lang:
                return _Transcript(content=state.content, lang=state.lang)
            if state.status is _JobStatus.FAILED:
                raise _unavailable("job failed")
        raise _unavailable("job timed out", code=FailureCode.TIMEOUT)

    def _captions(self, request: TranscriptRequest, transcript: _Transcript) -> Captions:
        # The service answers in another language when the wanted one has no captions. That is
        # delivered as such; the call is paid for either way.
        if not names_a_language(transcript.lang):
            raise CaptionsRefusedError(FailureCode.LANGUAGE_UNAVAILABLE, (transcript.lang,))
        snippets = [
            TimedText(line.text, line.offset / MS_PER_SECOND, line.duration / MS_PER_SECOND)
            for line in transcript.content
        ]
        segments = bound_segments(snippets, self._max_segments)
        if not segments.kept:
            raise CaptionsRefusedError(FailureCode.NO_CAPTIONS)
        if segments.cut:
            _log.warning("transcript truncated", video_id=request.video_id, kept=len(segments.kept))
        kind = _kind_from_line_overlap(transcript.content)
        return Captions(
            # An unknown track is sent as MANUAL: the backend reads the spoken language from
            # GENERATED tracks, and an uploaded one can be a translation.
            kind=kind or TrackKind.MANUAL,
            kind_is_known=kind is not None,
            source_language=transcript.lang,
            segments=segments.kept,
            translation=None,
        )
