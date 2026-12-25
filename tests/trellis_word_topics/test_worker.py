"""The action and the classifier against the contract; the model is a stand-in."""

import json
from collections.abc import Sequence

import pytest

from tests.support import CONTRACTS_DIR
from trellis_events.envelope import Envelope
from trellis_events.generated.review_word_saved_v1 import EVENT_TYPE
from trellis_events.inbox.memory import InMemoryInboxGuard
from trellis_events.payloads.registry import default_payload_registry
from trellis_events.pipeline.model import Delivery, InboundEvent
from trellis_events.pipeline.settings import PipelineReport
from trellis_events.worker import worker_registry
from trellis_sdk.errors import NotFoundError, ProblemDetail, ServerError
from trellis_sdk.generated.models.common import Topic
from trellis_word_topics.action import SortWord
from trellis_word_topics.classifier import TopicClassifier
from trellis_word_topics.constants import WORKER_NAME
from trellis_word_topics.model import SortedWord
from trellis_word_topics.topics import TOPIC_DESCRIPTIONS

_MARGIN = 0.07
_ORDER = tuple(TOPIC_DESCRIPTIONS)


class FakeEmbedder:
    """Topics are the unit vectors; a query scores each topic as told."""

    def __init__(self, **scores: float) -> None:
        self._query = [scores.get(topic.name, 0.0) for topic in _ORDER]
        self.queries: list[str] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if len(texts) == len(_ORDER):
            return [[float(i == j) for j in range(len(_ORDER))] for i in range(len(_ORDER))]
        self.queries.extend(texts)
        return [self._query for _ in texts]


class FakeSink:
    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.sent: list[tuple[str, SortedWord]] = []

    def send(self, card_id: str, result: SortedWord) -> bool:
        if self.errors:
            raise self.errors.pop(0)
        self.sent.append((card_id, result))
        return True


def _event() -> InboundEvent:
    example = CONTRACTS_DIR / "examples" / "review.word-saved.v1.json"
    envelope = Envelope.model_validate(json.loads(example.read_text(encoding="utf-8")))
    payload = default_payload_registry().parse(envelope)
    delivery = Delivery(b"", None, {}, EVENT_TYPE, 0, 0)
    return InboundEvent(delivery, envelope, payload, attempt=1)


def _action(embedder: FakeEmbedder, sink: FakeSink) -> SortWord[object]:
    classifier = TopicClassifier(embedder, not_clear_margin=_MARGIN)
    return SortWord(InMemoryInboxGuard(WORKER_NAME), classifier, sink, PipelineReport())


def _error[E: (NotFoundError, ServerError)](kind: type[E], status: int) -> E:
    return kind(status, ProblemDetail(status=status), "PUT", "https://api.example.test")


def test_the_worker_is_registered() -> None:
    assert WORKER_NAME in {status.name for status in worker_registry().summary(load=True)}


def test_every_topic_of_the_contract_can_be_chosen() -> None:
    assert set(TOPIC_DESCRIPTIONS) == set(Topic)


def test_a_clear_word_gets_its_topic_and_the_model_sees_its_sentence() -> None:
    embedder, sink = FakeEmbedder(FOOD=0.6, HOME=0.4), FakeSink()

    _action(embedder, sink).act(_event())

    assert sink.sent == [("4001", SortedWord(Topic.FOOD))]
    assert "These recipes come from my grandmother." in embedder.queries[0]


def test_an_unclear_word_gets_no_topic_and_two_suggestions() -> None:
    sink = FakeSink()

    _action(FakeEmbedder(FOOD=0.6, HOME=0.56, WORK=0.3), sink).act(_event())

    assert sink.sent == [("4001", SortedWord(None, (Topic.FOOD, Topic.HOME)))]


def test_the_same_event_twice_sends_one_result() -> None:
    sink = FakeSink()
    action = _action(FakeEmbedder(FOOD=0.6), sink)

    action.act(_event())
    action.act(_event())

    assert len(sink.sent) == 1


def test_a_removed_card_settles_the_event() -> None:
    sink = FakeSink(_error(NotFoundError, 404))

    _action(FakeEmbedder(FOOD=0.6), sink).act(_event())

    assert sink.sent == []


def test_a_backend_failure_is_retried_and_then_lands() -> None:
    sink = FakeSink(_error(ServerError, 503))
    action = _action(FakeEmbedder(FOOD=0.6), sink)

    with pytest.raises(ServerError):
        action.act(_event())
    action.act(_event())

    assert len(sink.sent) == 1
