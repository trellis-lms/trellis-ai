"""The action: once per event, either sort a public video or check again whether it can be shown."""

from trellis_core.errors import PermanentError
from trellis_core.logs import get_logger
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
from trellis_video_public_sort.availability.base import AvailabilityDeferredError
from trellis_video_public_sort.availability.registry import AvailabilityLookup
from trellis_video_public_sort.model import VideoToSort
from trellis_video_public_sort.sink import GroupSink
from trellis_video_public_sort.sorter import VideoSorter

_log = get_logger(__name__)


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
                        self._sort(payload)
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

    def _sort(self, payload: VideoPublicSortRequestedV1) -> None:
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
        _log.info(
            "video sorted",
            video_id=payload.video_id,
            kind=result.kind.value if result.kind else None,
            topic=result.topic.value if result.topic else None,
            level=result.level.value if result.level else None,
            spoken_language=result.spoken_language,
        )
