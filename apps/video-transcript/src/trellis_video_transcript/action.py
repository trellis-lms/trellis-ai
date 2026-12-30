"""The action: fetch captions once per event and hand READY or FAILED to the outbox to report."""

import time
from dataclasses import replace

from trellis_core.errors import PermanentError
from trellis_core.logs import get_logger
from trellis_events.generated.video_transcript_requested_v1 import VideoTranscriptRequestedV1
from trellis_events.inbox.base import InboxGuard
from trellis_events.pipeline.model import InboundEvent
from trellis_events.pipeline.settings import PipelineReport
from trellis_video_transcript.errors import CaptionsRefusedError, UpstreamUnavailableError
from trellis_video_transcript.model import (
    FailureCode,
    Outcome,
    TranscriptRequest,
    TranscriptResult,
)
from trellis_video_transcript.oembed import VideoInfoSource
from trellis_video_transcript.outbox import ReportOutbox
from trellis_video_transcript.sources.base import CaptionSource

_log = get_logger(__name__)


class RecordTranscript[TxT]:
    def __init__(
        self,
        inbox: InboxGuard[TxT],
        captions: CaptionSource,
        video_info: VideoInfoSource,
        outbox: ReportOutbox,
        report: PipelineReport,
        *,
        max_attempts: int,
    ) -> None:
        self._inbox = inbox
        self._captions = captions
        self._video_info = video_info
        self._outbox = outbox
        self._report = report
        self._max_attempts = max_attempts

    def act(self, event: InboundEvent) -> None:
        payload = event.payload
        if not isinstance(payload, VideoTranscriptRequestedV1):
            raise PermanentError(f"unexpected payload {type(payload).__name__}")
        request = TranscriptRequest(
            transcript_id=payload.transcript_id,
            video_id=payload.video_id,
            language=payload.language,
            translate_to=payload.translate_to,
            prefer_hosted=bool(payload.prefer_hosted_captions),
            # Events written before the field are the first request of their transcript.
            request_attempt=payload.attempt or 1,
        )
        envelope = event.envelope
        request = replace(request, event_id=str(envelope.event_id), attempt=event.attempt)
        try:
            with self._inbox.transaction(envelope.event_id, envelope.correlation_id) as tx:
                if tx is None:
                    self._report.increment("duplicates")
                    _log.info("duplicate delivery skipped")
                    return
                self._outbox.discard_superseded(request.transcript_id, request.request_attempt)
                if self._outbox.resend(request.transcript_id):
                    _log.info("stored result reused", transcript_id=request.transcript_id)
                    return
                started = time.monotonic()
                result = self._resolve(request)
                resolved = time.monotonic()
                self._submit(request, result)
                _log_fetched(request, result, resolved - started, time.monotonic() - resolved)
                _log.info(
                    "transcript result recorded",
                    transcript_id=request.transcript_id,
                    outcome=result.outcome.value,
                    failure_code=result.failure_code.value if result.failure_code else None,
                )
        except PermanentError:
            raise
        except Exception as exc:
            if event.attempt >= self._max_attempts:
                self._report_exhausted(request, exc)
            raise

    def _submit(self, request: TranscriptRequest, result: TranscriptResult) -> None:
        self._outbox.submit(
            request.transcript_id, request.event_id, request.request_attempt, result
        )

    def _resolve(self, request: TranscriptRequest) -> TranscriptResult:
        try:
            captions = self._captions.fetch(request)
        except CaptionsRefusedError as refused:
            return TranscriptResult.failed(
                refused.code, refused.available_languages, refused.sources_changed_at
            )
        return TranscriptResult(
            Outcome.READY, video=self._video_info.lookup(request.video_id), captions=captions
        )

    def _report_exhausted(self, request: TranscriptRequest, error: Exception) -> None:
        """Last attempt failed: tell the backend before the pipeline dead-letters the event.

        Without this the transcript would stay PENDING forever, because a dead-lettered event is
        not seen again until someone replays it.
        """
        code = FailureCode.UPSTREAM_ERROR
        changed_at = None
        if isinstance(error, UpstreamUnavailableError):
            code, changed_at = error.code, error.sources_changed_at
        try:
            # A result that was fetched and is waiting must not be overwritten by a failure.
            if not self._outbox.has_result(request.transcript_id):
                self._submit(request, TranscriptResult.failed(code, sources_changed_at=changed_at))
        except Exception:  # noqa: BLE001 - the original error is the one the DLQ must record
            _log.exception("could not report the failure to the backend", failure_code=code.value)


def _log_fetched(
    request: TranscriptRequest, result: TranscriptResult, resolve_s: float, report_s: float
) -> None:
    captions = result.captions
    if captions is None or captions.timings is None:
        return
    timings = captions.timings
    # What resolving took beyond the captions themselves: looking the video up.
    lookup_s = resolve_s - timings.fetch - timings.punctuation - timings.joining
    _log.info(
        "captions fetched",
        video_id=request.video_id,
        source=(captions.source or "").lower(),
        segments=len(captions.segments),
        translated=captions.translation is not None,
        fetch_seconds=round(timings.fetch, 3),
        lookup_seconds=round(lookup_s, 3),
        punctuation_seconds=round(timings.punctuation, 3),
        joining_seconds=round(timings.joining, 3),
        report_seconds=round(report_s, 3),
    )
