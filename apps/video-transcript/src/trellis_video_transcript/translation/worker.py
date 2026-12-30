"""Plugin entry point (``trellis.workers`` -> ``video-translation``)."""

from collections.abc import Callable
from pathlib import Path

from pydantic import SecretStr

from trellis_core.env_vars import get_settings
from trellis_core.json_types import JsonObject
from trellis_core.plugins import SupportStatus, plugin
from trellis_events.generated.video_transcript_translation_requested_v1 import EVENT_TYPE
from trellis_events.inbox.base import InboxGuard
from trellis_events.inbox.memory import InMemoryInboxGuard
from trellis_events.worker import WorkerContext, WorkerDefinition, WorkerParts
from trellis_sdk.client import TrellisClient
from trellis_video_transcript.config import ControlMode
from trellis_video_transcript.translation.action import TranslateTranscript
from trellis_video_transcript.translation.config import VideoTranslationConfig
from trellis_video_transcript.translation.constants import (
    DEFAULT_CONCURRENCY,
    WORKER_NAME,
    LlmProvider,
)
from trellis_video_transcript.translation.pool import ProviderPool
from trellis_video_transcript.translation.progress import Progress
from trellis_video_transcript.translation.providers import (
    BackendTranslators,
    EnvironmentTranslators,
    TranslatorSource,
)
from trellis_video_transcript.translation.sink import SdkTranscriptLines, SdkTranslationSink

# Under the home directory, unless TRELLIS_STATE_DIR says where.
_DEFAULT_STATE_DIR = Path(".local", "state", "trellis")


@plugin(
    name=WORKER_NAME,
    description="Translates a ready transcript on the server (LLM) for browsers without an on-device translator.",
    config=VideoTranslationConfig,
    status=SupportStatus.INCUBATING,
    capabilities=frozenset({"inbox", "backend-client"}),
)
class VideoTranslationWorker(WorkerDefinition):
    default_concurrency = DEFAULT_CONCURRENCY

    def build(self, worker_config: JsonObject, ctx: WorkerContext) -> WorkerParts:
        config = VideoTranslationConfig.model_validate(worker_config)
        # Fails fast with a ConfigurationError (exit 78) when the backend credentials are missing.
        client = TrellisClient.from_env()
        translators = self._translators(config, client)
        progress = Progress(get_settings().state_dir or Path.home() / _DEFAULT_STATE_DIR)

        def close_clients() -> None:
            progress.close()
            client.close()

        if ctx.database_url is not None:
            return self._postgres(
                ctx.database_url, ctx, config, translators, progress, client, close_clients
            )
        inbox = InMemoryInboxGuard(ctx.settings.consumer_name)
        return WorkerParts(
            event_types=frozenset({EVENT_TYPE}),
            action=self._action(inbox, ctx, config, translators, progress, client),
            close=close_clients,
        )

    @staticmethod
    def _translators(config: VideoTranslationConfig, client: TrellisClient) -> TranslatorSource:
        if config.control is ControlMode.BACKEND:
            return BackendTranslators(client.translation_provider, config)
        settings = get_settings()
        return EnvironmentTranslators.select(
            config,
            {
                LlmProvider.GEMINI: settings.gemini_api_key,
                LlmProvider.ANTHROPIC: settings.anthropic_api_key,
                LlmProvider.OPENAI: settings.openai_api_key,
            },
            ProviderPool(config.max_calls_per_provider),
        )

    @staticmethod
    def _action[TxT](
        inbox: InboxGuard[TxT],
        ctx: WorkerContext,
        config: VideoTranslationConfig,
        translators: TranslatorSource,
        progress: Progress,
        client: TrellisClient,
    ) -> TranslateTranscript[TxT]:
        return TranslateTranscript(
            inbox,
            SdkTranscriptLines(client.video_transcript),
            translators,
            SdkTranslationSink(client.video_transcript),
            ctx.report,
            batch_size=config.batch_size,
            max_attempts=ctx.settings.retry.max_attempts,
            stall_timeout_s=config.stall_timeout_s,
            job_timeout_s=config.job_timeout_s,
            concurrent_batches=config.concurrent_batches,
            progress=progress,
            word_meanings=config.word_meanings,
        )

    @staticmethod
    def _postgres(
        dsn: SecretStr,
        ctx: WorkerContext,
        config: VideoTranslationConfig,
        translators: TranslatorSource,
        progress: Progress,
        client: TrellisClient,
        close_clients: Callable[[], None],
    ) -> WorkerParts:
        # Imported lazily: psycopg is only installed with the postgres extra.
        from trellis_events.inbox.postgres import PostgresInboxGuard

        # One connection per event in progress, and one for the readiness probe.
        inbox = PostgresInboxGuard.connect(
            dsn, ctx.settings.consumer_name, max_size=ctx.settings.concurrency + 1
        )

        def close() -> None:
            inbox.close()
            close_clients()

        return WorkerParts(
            event_types=frozenset({EVENT_TYPE}),
            action=VideoTranslationWorker._action(
                inbox, ctx, config, translators, progress, client
            ),
            ready=inbox.check,
            close=close,
        )
