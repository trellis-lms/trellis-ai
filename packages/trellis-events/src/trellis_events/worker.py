"""What a worker author writes: a :class:`WorkerDefinition` plugin that returns the pipeline parts.

The framework owns the source, the DLQ, retries, acknowledgement and shutdown; a worker only says
which event types it consumes and supplies the filters, transformers and the action::

    @plugin(name="notification-stats", description="...", config=NotificationStatsConfig)
    class NotificationStatsWorker(WorkerDefinition):
        def build(self, worker_config, ctx):
            config = NotificationStatsConfig.model_validate(worker_config)
            return WorkerParts(event_types=frozenset({"notification.published"}), action=...)

Register it as an entry point in the ``trellis.workers`` group of the worker's ``pyproject.toml``.
"""

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import ClassVar

from pydantic import SecretStr

from trellis_core.json_types import JsonObject
from trellis_core.plugins import PluginRegistry
from trellis_events.constants import WORKER_ENTRY_POINT_GROUP
from trellis_events.payloads.registry import PayloadRegistry
from trellis_events.pipeline.roles import Action, Filter, Transformer
from trellis_events.pipeline.settings import PipelineReport, PipelineSettings


@dataclass(frozen=True)
class WorkerContext:
    settings: PipelineSettings
    report: PipelineReport
    payloads: PayloadRegistry
    #: ``TRELLIS_DATABASE_URL``: the default database for workers that keep state (inbox, tables).
    database_url: SecretStr | None = None


def _nothing() -> None:
    return None


def _always_ready() -> bool:
    return True


def _empty_status() -> JsonObject:
    return {}


def _no_gauges() -> Mapping[str, float]:
    return {}


@dataclass(frozen=True)
class WorkerParts:
    event_types: frozenset[str]
    action: Action
    filters: Sequence[Filter] = ()
    transformers: Sequence[Transformer] = ()
    #: Worker-specific numbers for ``--format json`` output and the status endpoint.
    status: Callable[[], JsonObject] = field(default=_empty_status)
    #: Worker-specific gauges for /metrics, exported as ``trellis_worker_<name>``.
    gauges: Callable[[], Mapping[str, float]] = field(default=_no_gauges)
    #: Readiness of the worker's own dependencies (e.g. the inbox database) for /health/ready.
    ready: Callable[[], bool] = field(default=_always_ready)
    #: Releases worker resources (connection pools); called once after the pipeline closed.
    close: Callable[[], None] = field(default=_nothing)


class WorkerDefinition(ABC):
    #: Events of different keys handled at once when the config sets no ``concurrency``. A worker
    #: raises it only when everything it builds is safe to call from several threads.
    default_concurrency: ClassVar[int] = 1

    @abstractmethod
    def build(self, worker_config: JsonObject, ctx: WorkerContext) -> WorkerParts:
        """Validates ``worker_config`` with the worker's own ConfigModel and wires the parts."""


class SharedWorkerDefinition(WorkerDefinition):
    """Several consumers in one process, for handlers that share something costly, such as a model.

    Each consumer has its own name (inbox key and Kafka group id), source, DLQ, retries, report and
    thread, exactly as if it ran alone; the process has one health endpoint and stops as a whole.
    """

    consumer_names: ClassVar[tuple[str, ...]]

    @abstractmethod
    def build_consumers(
        self, worker_config: JsonObject, contexts: Mapping[str, WorkerContext]
    ) -> Mapping[str, WorkerParts]:
        """Like :meth:`build`, for every name in ``consumer_names``, which ``contexts`` is keyed by."""

    def build(self, worker_config: JsonObject, ctx: WorkerContext) -> WorkerParts:
        raise NotImplementedError("a shared worker is built with build_consumers")


def worker_registry() -> PluginRegistry[WorkerDefinition]:
    """Workers installed in this environment, discovered from entry points."""
    return PluginRegistry[WorkerDefinition](
        WorkerDefinition,
        WORKER_ENTRY_POINT_GROUP,
        install_hint="uv sync --package trellis-{extra}",
    )
