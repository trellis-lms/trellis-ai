"""The action: read a transcript once per event and report READY or FAILED."""

import json

from trellis_core.errors import PermanentError
from trellis_core.logs import get_logger
from trellis_events.generated.video_transcript_readings_requested_v1 import (
    VideoTranscriptReadingsRequestedV1,
)
from trellis_events.inbox.base import InboxGuard
from trellis_events.pipeline.model import InboundEvent
from trellis_events.pipeline.settings import PipelineReport
from trellis_sdk.errors import BadRequestError, UnprocessableError
from trellis_transcript_readings.constants import MAX_BODY_BYTES
from trellis_transcript_readings.engine import EngineRegistry, UnsupportedScriptError
from trellis_transcript_readings.model import (
    ReadingFailureCode,
    ReadingOutcome,
    ReadingsJob,
    ReadingsResult,
)
from trellis_transcript_readings.sink import ReadingSink, TranscriptLines

_log = get_logger(__name__)


def body_bytes(result: ReadingsResult) -> int:
    """The size of the request as the client writes it: compact JSON in UTF-8."""
    return len(json.dumps(result.to_body(), ensure_ascii=False, separators=(",", ":")).encode())


class RecordReadings[TxT]:
    def __init__(
        self,
        inbox: InboxGuard[TxT],
        transcripts: TranscriptLines,
        engines: EngineRegistry,
        sink: ReadingSink,
        report: PipelineReport,
        *,
        max_attempts: int,
    ) -> None:
        self._inbox = inbox
        self._transcripts = transcripts
        self._engines = engines
        self._sink = sink
        self._report = report
        self._max_attempts = max_attempts

    def act(self, event: InboundEvent) -> None:
        payload = event.payload
        if not isinstance(payload, VideoTranscriptReadingsRequestedV1):
            raise PermanentError(f"unexpected payload {type(payload).__name__}")
        job = ReadingsJob(transcript_id=payload.transcript_id, language=payload.language)
        envelope = event.envelope
        try:
            with self._inbox.transaction(envelope.event_id, envelope.correlation_id) as tx:
                if tx is None:
                    self._report.increment("duplicates")
                    _log.info("duplicate delivery skipped")
                    return
                result = self._resolve(job)
                if result is None:
                    _log.warning("transcript is not ready, nothing to read")
                    return
                self._deliver(job, result)
                _log.info(
                    "readings result sent",
                    transcript_id=job.transcript_id,
                    language=job.language,
                    outcome=result.outcome.value,
                    failure_code=result.failure_code.value if result.failure_code else None,
                )
        except PermanentError:
            raise
        except Exception:
            if event.attempt >= self._max_attempts:
                # Without this the request would stay PENDING until the backend's pending timeout.
                self._report_failed(job, ReadingFailureCode.ENGINE_ERROR)
            raise

    def _resolve(self, job: ReadingsJob) -> ReadingsResult | None:
        lines = self._transcripts.lines(job.transcript_id)
        if lines is None:
            return None
        try:
            engine = self._engines.engine_for(job.language)
            if engine is None:
                # Not UNSUPPORTED_SCRIPT: the backend never asks again for that one, and a language
                # it asks about and this worker cannot read is a mismatch a release can fix.
                _log.error("no reading engine for the language", language=job.language)
                return ReadingsResult.failed(ReadingFailureCode.ENGINE_ERROR)
            result = ReadingsResult.ready(engine.read(lines))
        except UnsupportedScriptError as refused:
            _log.warning("script has no readings", reason=str(refused))
            return ReadingsResult.failed(ReadingFailureCode.UNSUPPORTED_SCRIPT)
        except Exception:  # noqa: BLE001 - an engine gives the same error for the same text
            _log.exception("the reading engine failed", transcript_id=job.transcript_id)
            return ReadingsResult.failed(ReadingFailureCode.ENGINE_ERROR)
        size = body_bytes(result)
        if size > MAX_BODY_BYTES:
            _log.error("readings are too large to send", bytes=size, limit=MAX_BODY_BYTES)
            return ReadingsResult.failed(ReadingFailureCode.OUTPUT_INVALID)
        return result

    def _deliver(self, job: ReadingsJob, result: ReadingsResult) -> None:
        try:
            self._sink.send(job.transcript_id, result)
        except (BadRequestError, UnprocessableError):
            # The backend rejected the body: the same body cannot pass on a retry, so settle the
            # request as failed instead of leaving it to the DLQ.
            if result.outcome is ReadingOutcome.READY:
                _log.error("readings rejected by the backend, reporting FAILED instead")
                self._report_failed(job, ReadingFailureCode.OUTPUT_INVALID)
            raise

    def _report_failed(self, job: ReadingsJob, code: ReadingFailureCode) -> None:
        try:
            self._sink.send(job.transcript_id, ReadingsResult.failed(code))
        except Exception:  # noqa: BLE001 - the original error is the one the DLQ must record
            _log.exception("could not report the failure to the backend", failure_code=code.value)
