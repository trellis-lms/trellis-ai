"""Plugin entry point (``trellis.workers`` -> ``transcript-readings``)."""

from collections.abc import Callable

from pydantic import SecretStr

from trellis_core.json_types import JsonObject
from trellis_core.plugins import SupportStatus, plugin
from trellis_events.generated.video_transcript_readings_requested_v1 import EVENT_TYPE
from trellis_events.inbox.base import InboxGuard
from trellis_events.inbox.memory import InMemoryInboxGuard
from trellis_events.worker import WorkerContext, WorkerDefinition, WorkerParts
from trellis_sdk.client import TrellisClient
from trellis_transcript_readings.action import RecordReadings
from trellis_transcript_readings.config import TranscriptReadingsConfig
from trellis_transcript_readings.constants import WORKER_NAME
from trellis_transcript_readings.engine import default_engine_registry
from trellis_transcript_readings.sink import SdkReadingSink, SdkTranscriptLines


@plugin(
    name=WORKER_NAME,
    description="Computes how the words of a ready Japanese or Simplified Chinese transcript are read.",
    config=TranscriptReadingsConfig,
    status=SupportStatus.INCUBATING,
    capabilities=frozenset({"inbox", "backend-client"}),
)
class TranscriptReadingsWorker(WorkerDefinition):
    def build(self, worker_config: JsonObject, ctx: WorkerContext) -> WorkerParts:
        TranscriptReadingsConfig.model_validate(worker_config)
        # Fails fast with a ConfigurationError (exit 78) when the backend credentials are missing.
        client = TrellisClient.from_env()
        if ctx.database_url is not None:
            return self._postgres(ctx.database_url, ctx, client, client.close)
        inbox = InMemoryInboxGuard(ctx.settings.consumer_name)
        return WorkerParts(
            event_types=frozenset({EVENT_TYPE}),
            action=self._action(inbox, ctx, client),
            close=client.close,
        )

    @staticmethod
    def _action[TxT](
        inbox: InboxGuard[TxT], ctx: WorkerContext, client: TrellisClient
    ) -> RecordReadings[TxT]:
        return RecordReadings(
            inbox,
            SdkTranscriptLines(client.video_transcript),
            default_engine_registry(),
            SdkReadingSink(client.video_transcript),
            ctx.report,
            max_attempts=ctx.settings.retry.max_attempts,
        )

    @staticmethod
    def _postgres(
        dsn: SecretStr,
        ctx: WorkerContext,
        client: TrellisClient,
        close_client: Callable[[], None],
    ) -> WorkerParts:
        # Imported lazily: psycopg is only installed with the postgres extra.
        from trellis_events.inbox.postgres import PostgresInboxGuard

        inbox = PostgresInboxGuard.connect(dsn, ctx.settings.consumer_name)

        def close() -> None:
            inbox.close()
            close_client()

        return WorkerParts(
            event_types=frozenset({EVENT_TYPE}),
            action=TranscriptReadingsWorker._action(inbox, ctx, client),
            ready=inbox.check,
            close=close,
        )
