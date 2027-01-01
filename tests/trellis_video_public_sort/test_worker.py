"""The action against the contract: what is sent, once, and what is left for a retry."""

import json

import pytest

from tests.support import CONTRACTS_DIR
from tests.trellis_video_public_sort.fakes import (
    FakeEmbedder,
    FakeSink,
    FakeSource,
    FakeVocabulary,
)
from trellis_events.envelope import Envelope
from trellis_events.generated.video_public_sort_requested_v1 import EVENT_TYPE
from trellis_events.inbox.memory import InMemoryInboxGuard
from trellis_events.payloads.registry import default_payload_registry
from trellis_events.pipeline.model import Delivery, InboundEvent
from trellis_events.pipeline.settings import PipelineReport
from trellis_events.worker import worker_registry
from trellis_sdk.errors import NotFoundError, ProblemDetail, ServerError
from trellis_sdk.generated.models.common import Privacy
from trellis_video_public_sort.action import SortPublicVideo
from trellis_video_public_sort.availability.base import (
    Availability,
    AvailabilityDeferredError,
    AvailabilityUnknownError,
    SourceName,
)
from trellis_video_public_sort.availability.registry import AvailabilityLookup
from trellis_video_public_sort.classifier import VideoClassifier
from trellis_video_public_sort.constants import WORKER_NAME
from trellis_video_public_sort.language import LangidDetector
from trellis_video_public_sort.level import LevelEstimator
from trellis_video_public_sort.model import Outcome, VideoKind
from trellis_video_public_sort.sorter import VideoSorter

_OPEN = Availability(Privacy.PUBLIC, True, False)


def _event(*, availability_known: bool = True) -> InboundEvent:
    example = CONTRACTS_DIR / "examples" / "video.public.sort-requested.v1.json"
    raw = json.loads(example.read_text(encoding="utf-8"))
    raw["payload"]["availabilityKnown"] = availability_known
    raw["payload"]["textSample"] = "Good morning. Today I want to talk about how we learn. " * 5
    envelope = Envelope.model_validate(raw)
    payload = default_payload_registry().parse(envelope)
    delivery = Delivery(b"", None, {}, EVENT_TYPE, 0, 0)
    return InboundEvent(delivery, envelope, payload, attempt=1)


def _availability_request() -> InboundEvent:
    example = CONTRACTS_DIR / "examples" / "video.public.availability-requested.v1.json"
    envelope = Envelope.model_validate_json(example.read_text(encoding="utf-8"))
    payload = default_payload_registry().parse(envelope)
    delivery = Delivery(b"", None, {}, envelope.event_type, 0, 0)
    return InboundEvent(delivery, envelope, payload, attempt=1)


def _action(sink: FakeSink, source: FakeSource) -> SortPublicVideo[object]:
    sorter = VideoSorter(
        VideoClassifier(FakeEmbedder({"TALK": 0.6}), kind_margin=0.11, topic_margin=0.1),
        LevelEstimator(FakeVocabulary()),
        LangidDetector(),
    )
    lookup = AvailabilityLookup([(SourceName.APIFY, source)])
    return SortPublicVideo(InMemoryInboxGuard(WORKER_NAME), sorter, lookup, sink, PipelineReport())


def _error[E: (NotFoundError, ServerError)](kind: type[E], status: int) -> E:
    return kind(status, ProblemDetail(status=status), "PUT", "https://api.example.test")


def test_the_worker_is_registered() -> None:
    assert WORKER_NAME in {status.name for status in worker_registry().summary(load=True)}


def test_known_availability_is_neither_asked_nor_reported() -> None:
    sink, source = FakeSink(), FakeSource()

    _action(sink, source).act(_event())

    [(video_id, result, availability)] = sink.sent
    found = result.classification
    assert (video_id, found.kind) == ("dQw4w9WgXcQ", VideoKind.TALK)
    assert found.outcome is Outcome.GUESSED
    assert found.topic is not None
    assert availability is None
    assert source.asked == []


def test_unknown_availability_is_reported_with_the_groups() -> None:
    sink = FakeSink()

    _action(sink, FakeSource(_OPEN)).act(_event(availability_known=False))

    assert sink.sent[0][2] == _OPEN


def test_without_an_answer_nothing_is_reported_and_the_event_is_retried() -> None:
    sink = FakeSink()
    action = _action(sink, FakeSource(None, _OPEN))

    with pytest.raises(AvailabilityUnknownError):
        action.act(_event(availability_known=False))
    assert sink.sent == []
    action.act(_event(availability_known=False))

    assert len(sink.sent) == 1


def test_each_failed_attempt_is_reported_and_retried() -> None:
    sink = FakeSink(_error(ServerError, 503))
    action = _action(sink, FakeSource())

    with pytest.raises(ServerError):
        action.act(_event())

    assert sink.failures == [("dQw4w9WgXcQ", "ServerError")]


def test_the_same_event_twice_sends_one_result() -> None:
    sink = FakeSink()
    action = _action(sink, FakeSource())

    action.act(_event())
    action.act(_event())

    assert len(sink.sent) == 1


def test_a_removed_video_settles_the_event() -> None:
    sink = FakeSink(_error(NotFoundError, 404))

    _action(sink, FakeSource()).act(_event())

    assert sink.sent == []


def test_a_backend_failure_is_retried_and_then_lands() -> None:
    sink = FakeSink(_error(ServerError, 503))
    action = _action(sink, FakeSource())

    with pytest.raises(ServerError):
        action.act(_event())
    action.act(_event())

    assert len(sink.sent) == 1


def test_a_repeated_check_writes_availability_and_never_groups() -> None:
    sink, source = FakeSink(), FakeSource(_OPEN)

    _action(sink, source).act(_availability_request())

    assert sink.checked == [("dQw4w9WgXcQ", _OPEN)]
    assert sink.sent == []


@pytest.mark.parametrize("event", [_availability_request(), _event(availability_known=False)])
def test_a_check_the_cap_turned_away_is_put_off_and_not_retried(event: InboundEvent) -> None:
    sink, source = FakeSink(), FakeSource(AvailabilityDeferredError("cap"))

    _action(sink, source).act(event)

    assert sink.deferred == ["dQw4w9WgXcQ"]
    assert sink.sent == []
    assert sink.checked == []
