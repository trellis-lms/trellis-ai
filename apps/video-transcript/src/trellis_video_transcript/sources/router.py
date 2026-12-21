"""Walks the configured caption sources until one delivers.

What each answer does: captions end the walk; a private or login-gated video stops it (every source
would say the same); "no captions" or "wrong language" and "cannot answer now" move on to the next
source. Only when nobody delivered does the router raise: a refusal if some source gave a settled
answer, else a retryable :class:`UpstreamUnavailableError` for the pipeline.
"""

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from trellis_core.logs import get_logger
from trellis_video_transcript.errors import (
    CaptionsRefusedError,
    SourceUnavailableError,
    UpstreamUnavailableError,
)
from trellis_video_transcript.model import Captions, FailureCode, TranscriptRequest
from trellis_video_transcript.sources.base import CaptionSource, SourceName

_log = get_logger(__name__)

_STOPPING: frozenset[FailureCode] = frozenset(
    {FailureCode.VIDEO_UNAVAILABLE, FailureCode.LOGIN_REQUIRED}
)
# A wrong language tells the learner more than a missing track, so it wins when sources disagree.
_REFUSAL_PRIORITY: tuple[FailureCode, ...] = (
    FailureCode.LANGUAGE_UNAVAILABLE,
    FailureCode.NO_CAPTIONS,
)


@dataclass(frozen=True)
class RoutedSource:
    name: SourceName
    source: CaptionSource
    is_paid: bool
    only_for_requesters_without_listening: bool


class CaptionSourceRouter:
    def __init__(
        self,
        sources: Sequence[RoutedSource],
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._sources = tuple(sources)
        self._now = now
        self._resting_until: dict[SourceName, datetime] = {}
        self._lock = threading.Lock()

    def close(self) -> None:
        for routed in self._sources:
            routed.source.close()

    def fetch(self, request: TranscriptRequest) -> Captions:
        refusals: list[FailureCode] = []
        unavailable: list[FailureCode] = []
        for routed in self._to_ask(request):
            try:
                captions = routed.source.fetch(request)
            except CaptionsRefusedError as exc:
                if exc.code in _STOPPING:
                    raise
                refusals.append(exc.code)
                _log.info(
                    "caption source has no usable track",
                    video_id=request.video_id,
                    source=routed.name.value,
                    code=exc.code.value,
                )
            except SourceUnavailableError as exc:
                unavailable.append(exc.code)
                self._rest(routed.name, exc.rest)
                _log.warning(
                    "caption source unavailable, trying the next",
                    video_id=request.video_id,
                    source=routed.name.value,
                    reason=exc.reason,
                )
            else:
                _log.info(
                    "captions fetched",
                    video_id=request.video_id,
                    source=routed.name.value,
                    segments=len(captions.segments),
                    translated=captions.translation is not None,
                )
                return captions
        for code in _REFUSAL_PRIORITY:
            if code in refusals:
                raise CaptionsRefusedError(code)
        if unavailable:
            blocked = FailureCode.UPSTREAM_BLOCKED in unavailable
            raise UpstreamUnavailableError(
                FailureCode.UPSTREAM_BLOCKED if blocked else FailureCode.UPSTREAM_ERROR,
                "no caption source could answer",
            )
        raise UpstreamUnavailableError(
            FailureCode.UPSTREAM_ERROR, "no caption source applies to this request"
        )

    def _to_ask(self, request: TranscriptRequest) -> list[RoutedSource]:
        applicable = [
            routed
            for routed in self._sources
            if request.prefer_hosted or not routed.only_for_requesters_without_listening
        ]
        now = self._now()
        with self._lock:
            ready = [
                routed for routed in applicable if self._resting_until.get(routed.name, now) <= now
            ]
        if ready:
            return ready
        # YouTube must still be retried by the pipeline when it is the only way in, so a free
        # source is asked even while resting; a paid one is never hammered.
        return [routed for routed in applicable if not routed.is_paid]

    def _rest(self, name: SourceName, rest: timedelta | None) -> None:
        if rest is None:
            return
        with self._lock:
            self._resting_until[name] = self._now() + rest
