"""Assembles a runnable pipeline from a worker plugin and a config file.

Config file (``.toml`` or ``.json``; ``${VAR}`` expanded, unset variables are errors)::

    [pipeline]
    consumer_name = "notification-stats"
    failure_mode = "CONTINUE"        # or THROW
    [pipeline.retry]
    max_attempts = 4

    [transport]
    type = "kafka"                   # or "inmemory"
    bootstrap_servers = "${TRELLIS_KAFKA_BOOTSTRAP_SERVERS}"

    [worker]                         # validated by the worker's own ConfigModel
    store = "memory"
"""

import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import ConfigDict, Field

from trellis_core.config import ConfigModel
from trellis_core.env_vars import get_settings
from trellis_core.errors import ConfigurationError, ExitCode
from trellis_core.json_types import JsonObject
from trellis_core.logs import get_logger
from trellis_core.plugins import get_plugin_meta
from trellis_core.secrets import MASK
from trellis_events.health import ConsumerProbe, HealthConfig, HealthServer
from trellis_events.payloads.registry import default_payload_registry
from trellis_events.pipeline.engine import Pipeline
from trellis_events.pipeline.roles import DlqPublisher, EventSource
from trellis_events.pipeline.settings import PipelineReport, PipelineSettings
from trellis_events.pipeline.shutdown import ShutdownSignal
from trellis_events.transports.memory import (
    InMemoryDlqPublisher,
    InMemorySource,
    InMemoryTransportConfig,
    read_raw_inputs,
)
from trellis_events.worker import (
    SharedWorkerDefinition,
    WorkerContext,
    WorkerParts,
    worker_registry,
)

_log = get_logger(__name__)

if TYPE_CHECKING:
    from trellis_events.transports.kafka import KafkaTransportConfig


class KafkaTransportRef(ConfigModel):
    """Kafka settings, validated lazily so the ``kafka`` extra is only needed when used."""

    model_config = ConfigDict(extra="allow")  # validated for real by KafkaTransportConfig
    type: Literal["kafka"] = "kafka"


class WorkerFileConfig(ConfigModel):
    pipeline: PipelineSettings
    transport: Annotated[
        InMemoryTransportConfig | KafkaTransportRef, Field(discriminator="type")
    ] = InMemoryTransportConfig()
    worker: JsonObject = {}
    health: HealthConfig = HealthConfig()


@dataclass
class RunnableConsumer:
    """One consumer of a worker: its pipeline and what was built for it."""

    pipeline: Pipeline
    parts: WorkerParts
    #: In-memory transport only: lets callers inspect the DLQ after a run.
    memory_dlq: InMemoryDlqPublisher | None = None
    #: Worker status captured right before its resources were closed.
    final_status: JsonObject = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.pipeline.settings.consumer_name


@dataclass
class RunnableWorker:
    name: str
    #: One, except for a :class:`SharedWorkerDefinition`.
    consumers: tuple[RunnableConsumer, ...]
    shutdown: ShutdownSignal
    health_config: HealthConfig = field(default_factory=HealthConfig)
    health_server: HealthServer | None = None
    _threads: dict[str, threading.Thread] = field(default_factory=dict)

    @property
    def pipeline(self) -> Pipeline:
        """The pipeline of a worker with one consumer."""
        (only,) = self.consumers
        return only.pipeline

    def run(self) -> ExitCode:
        health = self._start_health()
        try:
            return self._consume()
        finally:
            if health is not None:
                stopping = any(c.pipeline.stopping for c in self.consumers)
                if stopping and self.health_config.shutdown_grace_s > 0:
                    # Readiness already answers 503 (stopping); give probes time to see it.
                    time.sleep(self.health_config.shutdown_grace_s)
                health.stop()
            for consumer in self.consumers:
                self._close(consumer)

    def _consume(self) -> ExitCode:
        if len(self.consumers) == 1:
            return self.pipeline.run()
        exit_codes: dict[str, ExitCode] = {}

        def consume(consumer: RunnableConsumer) -> None:
            code = ExitCode.FAILURE
            try:
                code = consumer.pipeline.run()
            finally:
                exit_codes[consumer.name] = code
                # A process that has lost one consumer must stop, to be restarted whole.
                if code != ExitCode.OK:
                    self.shutdown.trigger()

        # Daemon threads, so that a second signal ends the process without waiting for them.
        self._threads = {
            c.name: threading.Thread(target=consume, args=(c,), name=c.name, daemon=True)
            for c in self.consumers
        }
        for thread in self._threads.values():
            thread.start()
        for thread in self._threads.values():
            thread.join()
        failed = any(code != ExitCode.OK for code in exit_codes.values())
        return ExitCode.FAILURE if failed else ExitCode.OK

    def _close(self, consumer: RunnableConsumer) -> None:
        # Snapshot before close(): the worker's resources (e.g. its pool) are gone afterwards.
        try:
            consumer.final_status = consumer.parts.status()
        except Exception:  # noqa: BLE001 - status is best effort; never mask the exit code
            _log.exception("worker status unavailable")
        consumer.parts.close()

    def _start_health(self) -> HealthServer | None:
        if not self.health_config.enabled:
            return None
        server = HealthServer(self.health_config, [self._probe(c) for c in self.consumers])
        server.start()
        self.health_server = server
        return server

    def _probe(self, consumer: RunnableConsumer) -> ConsumerProbe:
        pipeline, parts = consumer.pipeline, consumer.parts

        def running() -> bool:
            thread = self._threads.get(consumer.name)
            return not pipeline.stopping and (thread is None or thread.is_alive())

        return ConsumerProbe(
            consumer=consumer.name,
            checks={"source": pipeline.source.is_ready, "worker": parts.ready, "running": running},
            counters=lambda: _int_counters(pipeline.report.as_obj()),
            lag=pipeline.source.lag,
            gauges=parts.gauges,
        )


def _int_counters(report: JsonObject) -> dict[str, int]:
    return {k: v for k, v in report.items() if isinstance(v, int) and not isinstance(v, bool)}


def _pipeline_settings(name: str, settings: PipelineSettings) -> PipelineSettings:
    """``settings``, with the worker's own concurrency where the config does not set one."""
    if "concurrency" in settings.model_fields_set:
        return settings
    wanted = worker_registry().get(name).default_concurrency
    return settings.model_copy(update={"concurrency": min(wanted, settings.max_pending)})


def build_worker(name: str, config: WorkerFileConfig, shutdown: ShutdownSignal) -> RunnableWorker:
    config = config.model_copy(update={"pipeline": _pipeline_settings(name, config.pipeline)})
    definition = worker_registry().get(name)()
    payloads = default_payload_registry()
    database_url = get_settings().database_url

    def context(settings: PipelineSettings) -> WorkerContext:
        return WorkerContext(
            settings=settings,
            report=PipelineReport(),
            payloads=payloads,
            database_url=database_url,
        )

    if isinstance(definition, SharedWorkerDefinition):
        _require_own_topics(config)
        contexts = {
            consumer: context(config.pipeline.model_copy(update={"consumer_name": consumer}))
            for consumer in definition.consumer_names
        }
        built = definition.build_consumers(config.worker, contexts)
        wired = [(contexts[consumer], built[consumer]) for consumer in definition.consumer_names]
    else:
        ctx = context(config.pipeline)
        wired = [(ctx, definition.build(config.worker, ctx))]
    consumers = tuple(_consumer(config, ctx, parts, shutdown) for ctx, parts in wired)
    return RunnableWorker(name, consumers, shutdown, config.health)


def _require_own_topics(config: WorkerFileConfig) -> None:
    """One ``topics`` or ``group_id`` for all would give every consumer the same events."""
    if isinstance(config.transport, InMemoryTransportConfig):
        return
    kafka = _kafka_config(config.transport)
    if kafka.topics is not None or kafka.group_id is not None:
        raise ConfigurationError("a worker with several consumers sets no topics or group_id")


def _consumer(
    config: WorkerFileConfig, ctx: WorkerContext, parts: WorkerParts, shutdown: ShutdownSignal
) -> RunnableConsumer:
    source, dlq, memory_dlq = _transport(config, ctx.settings.consumer_name, parts)
    pipeline = Pipeline(
        settings=ctx.settings,
        source=source,
        action=parts.action,
        event_types=parts.event_types,
        payloads=ctx.payloads,
        dlq=dlq,
        filters=parts.filters,
        transformers=parts.transformers,
        shutdown=shutdown,
        report=ctx.report,
    )
    return RunnableConsumer(pipeline, parts, memory_dlq)


def _kafka_config(transport: KafkaTransportRef) -> "KafkaTransportConfig":
    try:
        # Imported here so deployments without the ``kafka`` extra can still run in memory.
        from trellis_events.transports.kafka import KafkaTransportConfig
    except ModuleNotFoundError as exc:
        raise ConfigurationError(
            "transport 'kafka' needs the extra: install trellis-events[kafka]"
        ) from exc
    return KafkaTransportConfig.model_validate(transport.model_dump())


def describe_config(config: WorkerFileConfig, name: str) -> JsonObject:
    """Fully validated config (transport and worker sections too), secrets masked: for --dry-run."""
    transport: ConfigModel = (
        config.transport
        if isinstance(config.transport, InMemoryTransportConfig)
        else _kafka_config(config.transport)
    )
    meta = get_plugin_meta(worker_registry().get(name))
    worker: JsonObject = {}
    if meta is not None and meta.config is not None:
        worker = meta.config.model_validate(config.worker).model_dump_redacted()
    elif config.worker:
        worker = {key: MASK for key in config.worker}  # unknown schema: show keys only
    return {
        "pipeline": _pipeline_settings(name, config.pipeline).model_dump_redacted(),
        "transport": transport.model_dump_redacted(),
        "worker": worker,
        "health": config.health.model_dump_redacted(),
    }


def _transport(
    config: WorkerFileConfig, consumer_name: str, parts: WorkerParts
) -> tuple[EventSource, DlqPublisher, InMemoryDlqPublisher | None]:
    transport = config.transport
    if isinstance(transport, InMemoryTransportConfig):
        source = InMemorySource(stop_when_drained=transport.drains())
        for body in read_raw_inputs(transport.inputs):
            source.put_raw(body)
        dlq = InMemoryDlqPublisher()
        return source, dlq, dlq
    kafka_config = _kafka_config(transport)
    from trellis_events.transports.kafka import KafkaDlqPublisher, KafkaSource

    topics = kafka_config.topics or sorted(parts.event_types)
    group = kafka_config.group_id or consumer_name
    kafka_source = KafkaSource(kafka_config, group_id=group, topics=topics)
    return kafka_source, KafkaDlqPublisher(kafka_config), None
