"""The shared worker: both consumers in one process around one model; the model is a stand-in."""

import sys
import threading
import types
from collections.abc import Mapping
from pathlib import Path

import pytest

from tests.support import CONTRACTS_DIR
from trellis_core.env_vars import get_settings
from trellis_core.errors import ExitCode
from trellis_core.json_types import JsonObject
from trellis_embedding.embedder import SentenceTransformerEmbedder
from trellis_events import runner
from trellis_events.generated.review_word_saved_v1 import EVENT_TYPE as WORD_SAVED
from trellis_events.generated.video_public_availability_requested_v1 import (
    EVENT_TYPE as AVAILABILITY_REQUESTED,
)
from trellis_events.generated.video_public_sort_requested_v1 import EVENT_TYPE as SORT_REQUESTED
from trellis_events.health import HealthConfig
from trellis_events.pipeline.model import InboundEvent
from trellis_events.pipeline.shutdown import ShutdownSignal
from trellis_events.worker import (
    SharedWorkerDefinition,
    WorkerContext,
    WorkerParts,
    worker_registry,
)
from trellis_sdk.auth import InternalKeyProvider
from trellis_sdk.client import TrellisClient

_EXAMPLE = CONTRACTS_DIR / "examples" / f"{WORD_SAVED}.v1.json"


class _Rows(list[list[float]]):
    def tolist(self) -> list[list[float]]:
        return list(self)


class _Model:
    loads = 0

    def __init__(self, *_: object, **__: object) -> None:
        _Model.loads += 1
        self.calls: list[str] = []
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def encode(self, sentences: list[str], *, normalize_embeddings: bool) -> _Rows:
        self.entered.set()
        assert self.release.wait(5)
        self.calls.append(sentences[0])
        return _Rows([[1.0, 0.0] for _ in sentences])


def _library(monkeypatch: pytest.MonkeyPatch, name: str, **members: object) -> None:
    module = types.ModuleType(name)
    module.__dict__.update(members)
    monkeypatch.setitem(sys.modules, name, module)


@pytest.fixture(autouse=True)
def _model_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    _Model.loads = 0
    _library(monkeypatch, "sentence_transformers", SentenceTransformer=_Model)
    _library(
        monkeypatch,
        "torch",
        set_num_threads=lambda _: None,
        set_num_interop_threads=lambda _: None,
    )
    _library(monkeypatch, "wordfreq")
    monkeypatch.setenv("TRELLIS_API_URL", "http://backend.example.test")
    monkeypatch.setenv("TRELLIS_API_INTERNAL_KEY", "test-key")
    monkeypatch.setenv("TRELLIS_WORD_TOPICS_DELEGATED_USER_ID", "11")
    monkeypatch.setenv("TRELLIS_VIDEO_PUBLIC_SORT_DELEGATED_USER_ID", "22")


def _config(inputs: list[str], *, health: bool = False) -> runner.WorkerFileConfig:
    return runner.WorkerFileConfig.model_validate(
        {
            "pipeline": {"consumer_name": "embedding"},
            "transport": {"type": "inmemory", "inputs": inputs},
            "health": HealthConfig(enabled=health, port=0).model_dump(),
        }
    )


def test_both_consumers_are_built_with_their_own_names_events_and_accounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    users: list[str | None] = []
    real = TrellisClient.from_env

    def from_env(user_id: str | None = None) -> TrellisClient:
        users.append(user_id)
        return real(user_id)

    monkeypatch.setattr(TrellisClient, "from_env", from_env)
    # The classifiers read the shape of the fixed descriptions only when they classify.
    worker = runner.build_worker("embedding", _config([]), ShutdownSignal())
    consumers = {c.name: c for c in worker.consumers}

    assert set(consumers) == {"word-topics", "video-public-sort"}
    assert consumers["word-topics"].parts.event_types == {WORD_SAVED}
    assert consumers["video-public-sort"].parts.event_types == {
        SORT_REQUESTED,
        AVAILABILITY_REQUESTED,
    }
    assert users == ["11", "22"]
    assert _Model.loads == 1
    for consumer in worker.consumers:
        consumer.parts.close()


def test_the_model_takes_turns_in_the_order_asked() -> None:
    embedder = SentenceTransformerEmbedder("model", "revision")
    model = embedder._model
    assert isinstance(model, _Model)
    model.release.clear()

    def backlog() -> None:
        embedder.embed(["first"])
        embedder.embed(["second"])

    busy = threading.Thread(target=backlog)
    busy.start()
    assert model.entered.wait(5)
    other = threading.Thread(target=embedder.embed, args=(["other consumer"],))
    other.start()
    while embedder._turns._work_queue.qsize() < 1:
        other.join(0.01)
    model.release.set()
    busy.join(5)
    other.join(5)

    assert model.calls == ["first", "other consumer", "second"]


class _Pair(SharedWorkerDefinition):
    """``slow`` finishes an event only after ``quick`` has handled one."""

    consumer_names = ("slow", "quick")
    quick_ran = threading.Event()

    def build_consumers(
        self, worker_config: JsonObject, contexts: Mapping[str, WorkerContext]
    ) -> Mapping[str, WorkerParts]:
        class Slow:
            def act(self, event: InboundEvent) -> None:
                assert _Pair.quick_ran.wait(5), "held up by the other consumer's event"

        class Quick:
            def act(self, event: InboundEvent) -> None:
                _Pair.quick_ran.set()

        return {
            "slow": WorkerParts(event_types=frozenset({WORD_SAVED}), action=Slow()),
            "quick": WorkerParts(
                event_types=frozenset({WORD_SAVED}), action=Quick(), ready=lambda: False
            ),
        }


@pytest.fixture
def pair(monkeypatch: pytest.MonkeyPatch) -> None:
    _Pair.quick_ran = threading.Event()
    registry = worker_registry()
    monkeypatch.setattr(registry, "get", lambda name: _Pair)
    monkeypatch.setattr(runner, "worker_registry", lambda: registry)


@pytest.mark.usefixtures("pair")
def test_one_consumer_does_not_wait_for_the_others_event(tmp_path: Path) -> None:
    worker = runner.build_worker("pair", _config([str(_EXAMPLE)]), ShutdownSignal())

    assert worker.run() is ExitCode.OK
    assert [c.pipeline.report.processed for c in worker.consumers] == [1, 1]


@pytest.mark.usefixtures("pair")
def test_health_covers_every_consumer_with_one_type_line_a_metric() -> None:
    worker = runner.build_worker("pair", _config([], health=True), ShutdownSignal())
    server = worker._start_health()
    assert server is not None
    try:
        ready, body = server.readiness()
        metrics = server.metrics()
    finally:
        server.stop()

    assert not ready
    checks = body["checks"]
    assert isinstance(checks, dict)
    assert checks["quick.worker"] == "DOWN"
    assert checks["slow.worker"] == "UP"
    assert metrics.count("# TYPE trellis_worker_ready gauge") == 1
    assert 'trellis_worker_ready{consumer="slow"} ' in metrics
    assert 'trellis_worker_events_received_total{consumer="quick"} 0' in metrics


@pytest.mark.usefixtures("pair")
def test_a_consumer_that_fails_stops_the_whole_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    shutdown = ShutdownSignal()
    worker = runner.build_worker("pair", _config([]), shutdown)

    def broken() -> None:
        raise RuntimeError("broker gone")

    # "slow" idles until stopped: run() returns only because the failure of "quick" stops it.
    monkeypatch.setattr(worker.consumers[1].pipeline.source, "events", broken)

    assert worker.run() is ExitCode.FAILURE
    assert shutdown.requested


def test_without_its_own_account_a_consumer_acts_as_the_shared_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TRELLIS_WORD_TOPICS_DELEGATED_USER_ID")
    monkeypatch.setenv("TRELLIS_API_DELEGATED_USER_ID", "33")

    with TrellisClient.from_env(get_settings().word_topics_delegated_user_id) as client:
        credentials = client.http._credentials
    assert isinstance(credentials, InternalKeyProvider)
    assert credentials.headers()["X-User-Id"] == "33"


def test_the_worker_is_registered() -> None:
    assert "embedding" in {status.name for status in worker_registry().summary(load=True)}
