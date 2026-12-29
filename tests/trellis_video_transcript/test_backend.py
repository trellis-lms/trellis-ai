"""What the worker reads from and reports to the backend, and what a stored result keeps."""

import contextlib
from datetime import timedelta
from pathlib import Path

import pytest
import structlog
from pydantic import ValidationError

from tests.trellis_video_transcript.fakes import (
    CHANGED_AT,
    NOW,
    FakeBackend,
    FakeCatalog,
    youtube,
)
from trellis_core.backoff import Backoff
from trellis_core.errors import TrellisError
from trellis_core.logs import LogKeys, bound_log_context
from trellis_events.envelope import Envelope
from trellis_events.generated.video_transcript_requested_v1 import (
    EVENT_TYPE,
    VideoTranscriptRequestedV1,
)
from trellis_events.inbox.memory import InMemoryInboxGuard
from trellis_events.pipeline.model import Delivery, InboundEvent
from trellis_events.pipeline.settings import PipelineReport
from trellis_sdk.generated.models.caption_source import (
    CaptionPolicyView,
    CaptionSourceView,
    WorkerProviderKeyView,
)
from trellis_sdk.generated.models.video_transcript import RecordTranscriptResultRequest
from trellis_video_transcript.action import RecordTranscript
from trellis_video_transcript.config import VideoTranscriptConfig
from trellis_video_transcript.errors import SourceUnavailableError, UpstreamUnavailableError
from trellis_video_transcript.model import FailureCode, TranscriptResult, VideoInfo
from trellis_video_transcript.outbox import ReportOutbox, ReportStore
from trellis_video_transcript.sources.base import SourceName
from trellis_video_transcript.sources.ledger import BackendLedger
from trellis_video_transcript.sources.policy import PolicyCatalog
from trellis_video_transcript.sources.router import CaptionSourceRouter

_RESTING = NOW + timedelta(hours=1)


class _Sink:
    def __init__(self, reachable: bool = True) -> None:
        self.reachable = reachable
        self.sent: list[RecordTranscriptResultRequest] = []

    def send(self, transcript_id: str, body: RecordTranscriptResultRequest) -> None:
        if not self.reachable:
            raise ConnectionError("no answer")
        self.sent.append(body)


class _NoVideoInfo:
    def lookup(self, video_id: str) -> VideoInfo | None:
        return None


def _outbox(directory: Path, sink: _Sink) -> ReportOutbox:
    return ReportOutbox(ReportStore(directory), sink, Backoff(base_delay_ms=1, max_delay_ms=1), 60)


def _event(attempt: int) -> InboundEvent:
    payload = VideoTranscriptRequestedV1.model_validate(
        {
            "transcriptId": "1",
            "videoId": "abcdefghijk",
            "language": "es",
            "translateTo": None,
            "requestedAt": NOW,
        }
    )
    envelope = Envelope.new(
        event_type=EVENT_TYPE,
        event_version=1,
        aggregate_type="VideoTranscript",
        aggregate_id="1",
        producer="test",
        payload={},
    )
    delivery = Delivery(b"", None, {}, EVENT_TYPE, 0, 0)
    return InboundEvent(delivery, envelope, payload, attempt=attempt)


def _backend() -> FakeBackend:
    source = CaptionSourceView.model_validate(
        {"source": "DAMI", "enabled": True, "available": True, "restingUntil": _RESTING}
    )
    policy = CaptionPolicyView(version=1, sources=[source], changed_at=CHANGED_AT)
    return FakeBackend(policy, [_key("1")])


def _key(revision: str) -> WorkerProviderKeyView:
    return WorkerProviderKeyView.model_validate(
        {"provider": "APIFY", "key": "test-key-0123456789", "revision": revision}
    )


def test_a_new_key_takes_the_rest_from_the_policy_and_reports_nothing() -> None:
    backend = _backend()
    clock = [0.0]
    catalog = PolicyCatalog(backend, VideoTranscriptConfig(), lambda: clock[0])
    first = catalog.snapshot()

    backend.keys = [_key("2")]
    clock[0] = 61.0
    second = catalog.snapshot()
    catalog.close()

    assert [source.revision for source in first.sources] == ["1"]
    assert [source.revision for source in second.sources] == ["2"]
    assert second.sources[0].resting_until == _RESTING
    assert second.changed_at == CHANGED_AT
    assert not second.unread
    assert backend.reports == []


def test_a_rest_is_reported_with_the_revision_of_its_key() -> None:
    backend = _backend()

    BackendLedger(backend).rest(SourceName.DAMI, _RESTING, "7")

    rests = backend.reports[0].rests
    assert rests is not None
    assert (rests[0].until, rests[0].key_revision) == (_RESTING, 7)


@pytest.mark.parametrize(
    ("code", "kept"), [(FailureCode.NO_CAPTIONS, True), (FailureCode.RATE_LIMITED, False)]
)
def test_only_a_settled_failure_stands_in_for_a_new_fetch(
    tmp_path: Path, code: FailureCode, kept: bool
) -> None:
    outbox = _outbox(tmp_path, _Sink(reachable=False))

    outbox.submit("1", "event", 1, TranscriptResult.failed(code))

    assert outbox.has_result("1") is kept
    outbox.close()


@pytest.mark.parametrize("final_attempt", [1, 4])
def test_a_reported_failure_carries_the_policy_it_followed(
    tmp_path: Path, final_attempt: int
) -> None:
    answer = (
        FailureCode.NO_CAPTIONS
        if final_attempt == 1
        else SourceUnavailableError(FailureCode.UPSTREAM_BLOCKED, "blocked")
    )
    sink = _Sink()
    outbox = _outbox(tmp_path, sink)
    action = RecordTranscript(
        InMemoryInboxGuard("video-transcript"),
        CaptionSourceRouter(FakeCatalog(youtube(answer))),
        _NoVideoInfo(),
        outbox,
        PipelineReport(),
        max_attempts=4,
    )

    with contextlib.suppress(UpstreamUnavailableError):
        action.act(_event(final_attempt))
    outbox.close()

    assert sink.sent[0].sources_changed_at == CHANGED_AT


def test_a_price_above_the_ceiling_is_refused() -> None:
    assert VideoTranscriptConfig().dami_price_usd == 0.0009
    with pytest.raises(ValidationError):
        VideoTranscriptConfig(dami_price_usd=0.003)


def test_keys_never_read_leave_the_catalog_unread() -> None:
    class NoKeys(FakeBackend):
        def read_provider_keys(self) -> list[WorkerProviderKeyView]:
            raise TrellisError("no answer")

    catalog = PolicyCatalog(NoKeys(_backend().policy, []), VideoTranscriptConfig())

    snapshot = catalog.snapshot()

    assert snapshot.unread
    assert snapshot.changed_at is None


class _CorrelationSink(_Sink):
    """Notes the correlation id the client would send: the one bound when it is called."""

    def __init__(self, reachable: bool = True) -> None:
        super().__init__(reachable)
        self.correlation_ids: list[object] = []

    def send(self, transcript_id: str, body: RecordTranscriptResultRequest) -> None:
        super().send(transcript_id, body)
        bound = structlog.contextvars.get_contextvars()
        self.correlation_ids.append(bound.get(LogKeys.CORRELATION_ID))


@pytest.mark.parametrize("correlation_id", ["request-0001", None])
def test_a_report_sent_after_a_restart_keeps_its_correlation_id(
    tmp_path: Path, correlation_id: str | None
) -> None:
    before = _outbox(tmp_path, _Sink(reachable=False))
    with bound_log_context(**{LogKeys.CORRELATION_ID: correlation_id}):
        before.submit("1", "event", 1, TranscriptResult.failed(FailureCode.NO_CAPTIONS))
    before.close()
    sink = _CorrelationSink()
    store = ReportStore(tmp_path)
    store.restart(0.0)

    ReportOutbox(store, sink, Backoff(base_delay_ms=1, max_delay_ms=1), 60).flush_due()

    assert sink.correlation_ids == [correlation_id]
