"""Plugin entry point (``trellis.workers`` -> ``video-transcript``)."""

from collections.abc import Callable, Mapping
from pathlib import Path

from pydantic import SecretStr

from trellis_core.backoff import Backoff
from trellis_core.env_vars import get_settings
from trellis_core.json_types import JsonObject
from trellis_core.logs import get_logger
from trellis_core.plugins import SupportStatus, plugin
from trellis_events.generated.video_transcript_requested_v1 import EVENT_TYPE
from trellis_events.inbox.base import InboxGuard
from trellis_events.inbox.memory import InMemoryInboxGuard
from trellis_events.worker import WorkerContext, WorkerDefinition, WorkerParts
from trellis_sdk.client import TrellisClient
from trellis_video_transcript.action import RecordTranscript
from trellis_video_transcript.config import ControlMode, VideoTranscriptConfig
from trellis_video_transcript.constants import (
    DEFAULT_CONCURRENCY,
    MS_PER_SECOND,
    WORKER_NAME,
)
from trellis_video_transcript.oembed import OEmbedVideoInfo
from trellis_video_transcript.outbox import ReportOutbox, ReportStore
from trellis_video_transcript.punctuation_model import load_punctuator
from trellis_video_transcript.sink import SdkResultSink
from trellis_video_transcript.sources.ledger import BackendLedger
from trellis_video_transcript.sources.policy import PolicyCatalog
from trellis_video_transcript.sources.registry import build_local_catalog
from trellis_video_transcript.sources.router import CaptionSourceRouter

_log = get_logger(__name__)

# Under the home directory, unless TRELLIS_STATE_DIR says where.
_DEFAULT_STATE_DIR = Path(".local", "state", "trellis")


@plugin(
    name=WORKER_NAME,
    description="Fetches YouTube captions (and a translation) for a requested video and reports them to the backend.",
    config=VideoTranscriptConfig,
    status=SupportStatus.INCUBATING,
    capabilities=frozenset({"inbox", "backend-client"}),
)
class VideoTranscriptWorker(WorkerDefinition):
    # A request mostly waits on other services, and one slow video must not hold up the rest.
    default_concurrency = DEFAULT_CONCURRENCY

    def build(self, worker_config: JsonObject, ctx: WorkerContext) -> WorkerParts:
        config = VideoTranscriptConfig.model_validate(worker_config)
        # Fails fast with a ConfigurationError (exit 78) when the backend credentials are missing.
        client = TrellisClient.from_env()
        video_info = OEmbedVideoInfo(config.request_timeout_s, config.proxy_url)
        captions = self._router(config, client)
        outbox = self._outbox(client)

        def close() -> None:
            outbox.close()
            captions.close()
            video_info.close()
            client.close()

        if ctx.database_url is not None:
            return self._postgres(
                ctx.database_url, ctx, config, captions, video_info, outbox, close
            )
        inbox = InMemoryInboxGuard(ctx.settings.consumer_name)
        return WorkerParts(
            event_types=frozenset({EVENT_TYPE}),
            action=self._action(inbox, ctx, captions, video_info, outbox),
            status=lambda: dict(_pending_gauges(outbox)),
            gauges=lambda: _pending_gauges(outbox),
            close=close,
        )

    @staticmethod
    def _outbox(client: TrellisClient) -> ReportOutbox:
        settings = get_settings()
        outbox = ReportOutbox(
            ReportStore(settings.state_dir or Path.home() / _DEFAULT_STATE_DIR),
            SdkResultSink(client.video_transcript),
            Backoff(
                base_delay_ms=round(settings.report_retry_base_delay_s * MS_PER_SECOND),
                max_delay_ms=round(settings.report_retry_max_delay_s * MS_PER_SECOND),
            ),
            settings.report_retry_budget_s,
        )
        outbox.start()
        return outbox

    @staticmethod
    def _router(config: VideoTranscriptConfig, client: TrellisClient) -> CaptionSourceRouter:
        wanted = config.join_sentences and config.restore_punctuation
        punctuator = load_punctuator(config.punctuation_budget_s) if wanted else None
        if punctuator is not None:
            punctuator.start()
        if config.control is ControlMode.LOCAL:
            _log.warning("caption sources follow the local file: no cap applies, for dry runs only")
            return CaptionSourceRouter(
                build_local_catalog(config, get_settings()),
                whole_sentences=config.join_sentences,
                punctuator=punctuator,
            )
        ledger = BackendLedger(client.caption_source)
        return CaptionSourceRouter(
            PolicyCatalog(client.caption_source, config),
            ledger,
            whole_sentences=config.join_sentences,
            punctuator=punctuator,
        )

    @staticmethod
    def _action[TxT](
        inbox: InboxGuard[TxT],
        ctx: WorkerContext,
        captions: CaptionSourceRouter,
        video_info: OEmbedVideoInfo,
        outbox: ReportOutbox,
    ) -> RecordTranscript[TxT]:
        return RecordTranscript(
            inbox,
            captions,
            video_info,
            outbox,
            ctx.report,
            max_attempts=ctx.settings.retry.max_attempts,
        )

    @staticmethod
    def _postgres(
        dsn: SecretStr,
        ctx: WorkerContext,
        config: VideoTranscriptConfig,
        captions: CaptionSourceRouter,
        video_info: OEmbedVideoInfo,
        outbox: ReportOutbox,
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
            action=VideoTranscriptWorker._action(inbox, ctx, captions, video_info, outbox),
            status=lambda: dict(_pending_gauges(outbox)),
            gauges=lambda: _pending_gauges(outbox),
            ready=inbox.check,
            close=close,
        )


def _pending_gauges(outbox: ReportOutbox) -> Mapping[str, float]:
    stats = outbox.stats()
    return {
        "pending_reports": stats.count,
        "oldest_pending_report_age_seconds": round(stats.oldest_age_s),
    }
