"""Walks the caption sources in order until one delivers.

What each answer does: captions end the walk; a private or login-gated video stops it (every source
would say the same); "no captions" or "wrong language" and "cannot answer now" move on to the next
source. Only when nobody delivered does the router raise: a refusal if some source gave an answer,
else a retryable :class:`UpstreamUnavailableError` for the pipeline.

"No captions" is final only when every enabled source with a usable key answered. If one was capped,
resting, failed or could not be asked, the refusal carries that transient code instead: the event
ends there, without a second paid call, and the backend lets a learner ask again later. A missing or
refused key does not count, because saving a key already asks again.

Every call is reserved with the ledger first and settled after it.

Delivered captions are joined into whole sentences here, the one place every source passes through.
"""

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Final, Protocol

from trellis_core.logs import get_logger
from trellis_sdk.spend import Admission, CallOutcome, Reservation
from trellis_video_transcript.errors import (
    CaptionsRefusedError,
    SourceUnavailableError,
    UpstreamUnavailableError,
)
from trellis_video_transcript.model import (
    Captions,
    FailureCode,
    StageSeconds,
    TrackKind,
    TranscriptRequest,
)
from trellis_video_transcript.punctuation import Punctuator
from trellis_video_transcript.sources.base import CaptionSource, Provider, SourceName
from trellis_video_transcript.sources.ledger import Call, CallLedger, NoLedger
from trellis_video_transcript.sources.segments import (
    apply_groups,
    join_sentences,
    split_at_sentence_ends,
)

_log = get_logger(__name__)

_STOPPING: Final[frozenset[FailureCode]] = frozenset(
    {FailureCode.VIDEO_UNAVAILABLE, FailureCode.LOGIN_REQUIRED}
)
# A wrong language tells the learner more than a missing track, so it wins when sources disagree.
_REFUSAL_PRIORITY: Final[tuple[FailureCode, ...]] = (
    FailureCode.LANGUAGE_UNAVAILABLE,
    FailureCode.NO_CAPTIONS,
)
# When nobody could answer, the most telling reason is the one the backend hears.
_UNAVAILABLE_PRIORITY: Final[tuple[FailureCode, ...]] = (
    FailureCode.UPSTREAM_BLOCKED,
    FailureCode.RATE_LIMITED,
    FailureCode.TIMEOUT,
    FailureCode.INCOMPLETE,
)
_CALL_OUTCOMES: Final[dict[FailureCode, CallOutcome]] = {
    FailureCode.NO_CAPTIONS: CallOutcome.NO_CAPTIONS,
    FailureCode.LANGUAGE_UNAVAILABLE: CallOutcome.NO_CAPTIONS,
    FailureCode.UPSTREAM_BLOCKED: CallOutcome.BLOCKED,
    FailureCode.RATE_LIMITED: CallOutcome.RATE_LIMITED,
    FailureCode.TIMEOUT: CallOutcome.TIMEOUT,
}
# A provider does not charge for these answers; any other call may have cost money.
_FREE_OUTCOMES: Final = frozenset(
    {CallOutcome.NO_CAPTIONS, CallOutcome.BLOCKED, CallOutcome.RATE_LIMITED}
)
# The backend accepts at most this many language tags.
_MAX_AVAILABLE_LANGUAGES: Final = 50
# The backend refuses a rest that ends more than a day ahead; the hour in hand covers clock drift.
_MAX_REPORTED_REST: Final = timedelta(hours=23)
_NANOS_PER_MS: Final = 1_000_000


@dataclass(frozen=True)
class RoutedSource:
    name: SourceName
    source: CaptionSource
    is_paid: bool
    only_for_requesters_without_listening: bool = False
    provider: Provider | None = None
    revision: str | None = None
    """Which saved key the adapter holds; a new key ends the cool-down of the old one."""
    cost_micros: int = 0
    """The most one call may cost, reserved before it is made."""
    price_micros: int = 0
    """What a delivered answer costs."""
    resting_until: datetime | None = None
    """A cool-down the backend knows about, possibly reported by another worker."""


@dataclass(frozen=True)
class CatalogSnapshot:
    """The sources as one request finds them."""

    sources: tuple[RoutedSource, ...]
    changed_at: datetime | None = None
    """``changedAt`` of the backend policy being followed; ``None`` when there is none."""
    unread: bool = False
    """The policy or the keys were never read, so a source the admin turned on may be missing."""


class SourceCatalog(Protocol):
    def snapshot(self) -> CatalogSnapshot:
        """The sources to ask, in order, as they stand now."""
        ...

    def close(self) -> None: ...


class StaticCatalog:
    def __init__(self, sources: Sequence[RoutedSource]) -> None:
        self._sources = tuple(sources)

    def snapshot(self) -> CatalogSnapshot:
        return CatalogSnapshot(self._sources)

    def close(self) -> None:
        for routed in self._sources:
            routed.source.close()


class CaptionSourceRouter:
    def __init__(
        self,
        catalog: SourceCatalog,
        ledger: CallLedger | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        *,
        whole_sentences: bool = True,
        punctuator: Punctuator | None = None,
    ) -> None:
        self._whole_sentences = whole_sentences
        self._punctuator = punctuator
        self._catalog = catalog
        self._ledger = ledger or NoLedger()
        self._now = now
        self._resting_until: dict[tuple[SourceName, str | None], datetime] = {}
        self._refused: set[tuple[SourceName, str | None]] = set()
        self._lock = threading.Lock()

    def close(self) -> None:
        if self._punctuator is not None:
            self._punctuator.close()
        self._catalog.close()

    def fetch(self, request: TranscriptRequest) -> Captions:
        snapshot = self._catalog.snapshot()
        try:
            return self._walk(snapshot, request)
        except (CaptionsRefusedError, UpstreamUnavailableError) as exc:
            exc.sources_changed_at = snapshot.changed_at
            raise

    def _walk(self, snapshot: CatalogSnapshot, request: TranscriptRequest) -> Captions:
        walk_started = time.monotonic()
        refusals: list[CaptionsRefusedError] = []
        unavailable: list[FailureCode] = []
        capped = False
        to_ask, rested = self._to_ask(snapshot.sources, request)
        # Why an enabled source with a usable key did not answer.
        missed: list[FailureCode] = [FailureCode.RATE_LIMITED for _ in rested]
        if snapshot.unread:
            missed.append(FailureCode.UPSTREAM_ERROR)
        for routed in to_ask:
            reservation = self._ledger.reserve(
                Call(
                    routed.name,
                    routed.is_paid,
                    routed.cost_micros,
                    request.event_id,
                    request.attempt,
                )
            )
            if reservation.admission is not Admission.GRANTED:
                if reservation.admission is Admission.CAPPED:
                    capped = True
                    missed.append(FailureCode.RATE_LIMITED)
                else:
                    missed.append(FailureCode.UPSTREAM_ERROR)
                continue
            started = time.monotonic_ns()
            try:
                captions = routed.source.fetch(request)
            except CaptionsRefusedError as exc:
                self._settle(
                    routed, reservation, _CALL_OUTCOMES.get(exc.code, CallOutcome.FAILED), started
                )
                if exc.code in _STOPPING:
                    raise
                refusals.append(exc)
                _log.info(
                    "caption source has no usable track",
                    video_id=request.video_id,
                    source=routed.name.value,
                    code=exc.code.value,
                )
            except SourceUnavailableError as exc:
                self._settle(
                    routed,
                    reservation,
                    _CALL_OUTCOMES.get(exc.code, CallOutcome.FAILED),
                    started,
                    key_rejected=exc.key_rejected,
                )
                unavailable.append(exc.code)
                if not exc.key_rejected:
                    missed.append(exc.code)
                self._back_off(routed, exc)
                _log.warning(
                    "caption source unavailable, trying the next",
                    video_id=request.video_id,
                    source=routed.name.value,
                    reason=exc.reason,
                )
            else:
                self._settle(routed, reservation, CallOutcome.SUCCEEDED, started)
                fetched = time.monotonic()
                punctuation_s = 0.0
                if self._whole_sentences:
                    captions, punctuation_s = self._punctuated(captions)
                    captions = _joined(captions, request)
                timings = StageSeconds(
                    fetch=fetched - walk_started,
                    punctuation=punctuation_s,
                    joining=time.monotonic() - fetched - punctuation_s,
                )
                return replace(captions, source=routed.name.value.upper(), timings=timings)
        raise _nothing_delivered(refusals, unavailable, capped, missed)

    def _punctuated(self, captions: Captions) -> tuple[Captions, float]:
        """``captions`` punctuated where they may be automatic, and the seconds it took."""
        may_be_automatic = captions.kind is TrackKind.GENERATED or not captions.kind_is_known
        if self._punctuator is None or not may_be_automatic:
            return captions, 0.0
        started = time.monotonic()
        lines = self._punctuator.restore(captions.segments, captions.source_language)
        return replace(captions, segments=lines), time.monotonic() - started

    def _settle(
        self,
        routed: RoutedSource,
        reservation: Reservation,
        outcome: CallOutcome,
        started_ns: int,
        *,
        key_rejected: bool = False,
    ) -> None:
        if key_rejected or outcome in _FREE_OUTCOMES:
            cost_micros = 0
        elif outcome is CallOutcome.SUCCEEDED:
            cost_micros = routed.price_micros
        else:
            # Nobody knows what an unclear call was charged, so the reserved ceiling stays.
            cost_micros = routed.cost_micros
        duration_ms = (time.monotonic_ns() - started_ns) // _NANOS_PER_MS
        self._ledger.settle(reservation, outcome, cost_micros, duration_ms)

    def _to_ask(
        self, sources: Sequence[RoutedSource], request: TranscriptRequest
    ) -> tuple[list[RoutedSource], list[RoutedSource]]:
        """The sources to ask, and those left out only because they are resting."""
        now = self._now()
        with self._lock:
            applicable = [
                routed
                for routed in sources
                if (request.prefer_hosted or not routed.only_for_requesters_without_listening)
                and (routed.name, routed.revision) not in self._refused
            ]
            ready = [
                routed
                for routed in applicable
                if self._resting_until.get((routed.name, routed.revision), now) <= now
                and (routed.resting_until is None or routed.resting_until <= now)
            ]
        # YouTube must still be retried by the pipeline when it is the only way in, so a free
        # source is asked even while resting; a paid one is never hammered.
        to_ask = ready or [routed for routed in applicable if not routed.is_paid]
        return to_ask, [routed for routed in applicable if routed not in to_ask]

    def _back_off(self, routed: RoutedSource, error: SourceUnavailableError) -> None:
        key = (routed.name, routed.revision)
        if error.key_rejected:
            # Only another key helps, and that key has another revision.
            with self._lock:
                self._refused.add(key)
            if routed.provider is not None and routed.revision is not None:
                self._ledger.reject_key(routed.provider, routed.revision)
        elif error.rest is not None:
            now = self._now()
            with self._lock:
                self._resting_until[key] = now + error.rest
            self._ledger.rest(
                routed.name, now + min(error.rest, _MAX_REPORTED_REST), routed.revision
            )


def _joined(captions: Captions, request: TranscriptRequest) -> Captions:
    """The captions with whole sentences. A translation follows the source's grouping only when its
    lines are the source's lines; otherwise it is dropped, and the backend can translate again."""
    lines = captions.segments
    translation = captions.translation
    if translation is not None and [line.start_ms for line in translation] != [
        line.start_ms for line in lines
    ]:
        _log.warning(
            "translation dropped, its lines do not match the captions", video_id=request.video_id
        )
        translation = None
    if translation is None:
        # A translation cannot be cut at the same places, so only captions without one are.
        lines = split_at_sentence_ends(lines)
    groups = join_sentences(lines, captions.source_language)
    segments = apply_groups(lines, groups, captions.source_language)
    if translation is not None:
        # Only as many groups as the source kept, so the two stay line for line.
        translation = apply_groups(
            translation, groups[: len(segments)], request.translate_to or captions.source_language
        )
        # The backend holds the two to one timeline, and only the source's ends are clipped.
        translation = tuple(
            replace(line, end_ms=original.end_ms)
            for line, original in zip(translation, segments, strict=False)
        )
    return replace(captions, segments=segments, translation=translation)


def _most_telling(codes: Sequence[FailureCode]) -> FailureCode:
    return next(
        (code for code in _UNAVAILABLE_PRIORITY if code in codes), FailureCode.UPSTREAM_ERROR
    )


def _nothing_delivered(
    refusals: Sequence[CaptionsRefusedError],
    unavailable: Sequence[FailureCode],
    capped: bool,
    missed: Sequence[FailureCode],
) -> CaptionsRefusedError | UpstreamUnavailableError:
    for code in _REFUSAL_PRIORITY:
        matching = [refusal for refusal in refusals if refusal.code is code]
        if not matching:
            continue
        if code is FailureCode.NO_CAPTIONS and missed:
            return CaptionsRefusedError(_most_telling(missed))
        languages = dict.fromkeys(
            language for refusal in matching for language in refusal.available_languages
        )
        return CaptionsRefusedError(code, tuple(languages)[:_MAX_AVAILABLE_LANGUAGES])
    if unavailable:
        return UpstreamUnavailableError(
            _most_telling(unavailable), "no caption source could answer"
        )
    if capped:
        return UpstreamUnavailableError(FailureCode.RATE_LIMITED, "every daily cap is used up")
    return UpstreamUnavailableError(
        FailureCode.UPSTREAM_ERROR, "no caption source applies to this request"
    )
