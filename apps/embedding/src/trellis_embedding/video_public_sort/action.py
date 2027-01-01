"""The action: once per event, either sort a public video or check again whether it can be shown."""

from typing import Final, LiteralString

from trellis_core.errors import PermanentError, TrellisError
from trellis_core.logs import get_logger
from trellis_embedding.video_public_sort.availability.base import AvailabilityDeferredError
from trellis_embedding.video_public_sort.availability.registry import AvailabilityLookup
from trellis_embedding.video_public_sort.model import Outcome, SortedVideo, VideoToSort
from trellis_embedding.video_public_sort.sink import GroupSink
from trellis_embedding.video_public_sort.sorter import VideoSorter
from trellis_events.generated.video_public_availability_requested_v1 import (
    VideoPublicAvailabilityRequestedV1,
)
from trellis_events.generated.video_public_sort_requested_v1 import (
    CaptionKind,
    VideoPublicSortRequestedV1,
)
from trellis_events.inbox.base import InboxGuard
from trellis_events.pipeline.model import InboundEvent
from trellis_events.pipeline.settings import PipelineReport
from trellis_sdk.errors import NotFoundError

_log = get_logger(__name__)

# One report entry per outcome, whose total is the counter.
_COUNTED: Final[dict[Outcome, LiteralString]] = {
    Outcome.SORTED: "video sort outcome: sorted",
    Outcome.GUESSED: "video sort outcome: guessed",
    Outcome.NOT_SORTABLE: "video sort outcome: not sortable",
}


class SortPublicVideo[TxT]:
    def __init__(
        self,
        inbox: InboxGuard[TxT],
        sorter: VideoSorter,
        availability: AvailabilityLookup,
        sink: GroupSink,
        report: PipelineReport,
    ) -> None:
        self._inbox = inbox
        self._sorter = sorter
        self._availability = availability
        self._sink = sink
        self._report = report

    def act(self, event: InboundEvent) -> None:
        payload = event.payload
        if not isinstance(payload, VideoPublicSortRequestedV1 | VideoPublicAvailabilityRequestedV1):
            raise PermanentError(f"unexpected payload {type(payload).__name__}")
        envelope = event.envelope
        with self._inbox.transaction(envelope.event_id, envelope.correlation_id) as tx:
            if tx is None:
                self._report.increment("duplicates")
                _log.info("duplicate delivery skipped")
                return
            try:
                try:
                    if isinstance(payload, VideoPublicAvailabilityRequestedV1):
                        self._check_again(payload.video_id)
                    else:
                        self._sort_and_report(payload, envelope.correlation_id)
                except AvailabilityDeferredError:
                    # Retries would find the cap just as used up and dead-letter the event.
                    self._sink.defer_availability(payload.video_id)
                    _log.info("video availability put off to tomorrow", video_id=payload.video_id)
            except NotFoundError:
                _log.info("video is gone, nothing to report", video_id=payload.video_id)

    def _check_again(self, video_id: str) -> None:
        # Availability only: sorting again could drop the groups the video already has.
        self._sink.send_availability(video_id, self._availability.check(video_id))
        _log.info("video availability checked", video_id=video_id)

    def _sort_and_report(
        self, payload: VideoPublicSortRequestedV1, correlation_id: str | None
    ) -> None:
        try:
            self._sort(payload, correlation_id)
        except (AvailabilityDeferredError, NotFoundError):
            raise
        except Exception as error:
            self._failed(payload.video_id, type(error).__name__, correlation_id)
            raise

    def _failed(self, video_id: str, error_class: str, correlation_id: str | None) -> None:
        self._report.info("video sort outcome: failed", context=video_id)
        _log.warning(
            "video sort outcome",
            video_id=video_id,
            correlation_id=correlation_id,
            outcome="FAILED",
            error_class=error_class,
        )
        # Each attempt reports; a later one that succeeds replaces it. The error that ended this
        # attempt is the one to raise, whether or not the report gets through.
        try:
            self._sink.send_failure(video_id, error_class)
        except TrellisError:
            _log.warning("could not report the failed sort", video_id=video_id, exc_info=True)

    def _sort(self, payload: VideoPublicSortRequestedV1, correlation_id: str | None) -> None:
        # Asked first: without an answer nothing is reported, and sorting would be wasted.
        availability = (
            None if payload.availability_known else self._availability.check(payload.video_id)
        )
        result = self._sorter.sort(
            VideoToSort(
                video_id=payload.video_id,
                language=payload.language,
                manual_captions=payload.caption_kind is CaptionKind.MANUAL,
                title=payload.title or "",
                channel=payload.channel_name or "",
                text=payload.text_sample,
                sample_end_ms=payload.sample_end_ms,
            )
        )
        self._sink.send(payload.video_id, result, availability)
        self._log_outcome(payload.video_id, result, correlation_id)

    def _log_outcome(self, video_id: str, result: SortedVideo, correlation_id: str | None) -> None:
        found = result.classification
        self._report.info(_COUNTED[found.outcome], context=video_id)
        _log.info(
            "video sort outcome",
            video_id=video_id,
            correlation_id=correlation_id,
            outcome=found.outcome.value,
            topics=[(score.answer.value, round(score.value, 3)) for score in found.topics],
            kinds=[(score.answer.value, round(score.value, 3)) for score in found.kinds],
            characters=found.characters,
            title_only=found.title_only,
            level=result.level.value if result.level else None,
            spoken_language=result.spoken_language,
        )
