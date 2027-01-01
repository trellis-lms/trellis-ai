"""Plugin entry point (``trellis.workers`` -> ``video-public-sort``)."""

from collections.abc import Callable

from pydantic import SecretStr

from trellis_core.json_types import JsonObject
from trellis_core.plugins import SupportStatus, plugin
from trellis_events.generated import (
    video_public_availability_requested_v1,
    video_public_sort_requested_v1,
)
from trellis_events.inbox.base import InboxGuard
from trellis_events.inbox.memory import InMemoryInboxGuard
from trellis_events.worker import WorkerContext, WorkerDefinition, WorkerParts
from trellis_sdk.client import TrellisClient
from trellis_sdk.spend import CallBudget
from trellis_video_public_sort.action import SortPublicVideo
from trellis_video_public_sort.availability.registry import (
    AvailabilityLookup,
    SavedKeys,
    build_lookup,
)
from trellis_video_public_sort.classifier import VideoClassifier
from trellis_video_public_sort.config import VideoPublicSortConfig
from trellis_video_public_sort.constants import WORKER_NAME
from trellis_video_public_sort.embedder import SentenceTransformerEmbedder
from trellis_video_public_sort.language import LangidDetector
from trellis_video_public_sort.level import LevelEstimator, WordfreqVocabulary
from trellis_video_public_sort.sink import SdkGroupSink
from trellis_video_public_sort.sorter import VideoSorter

_EVENT_TYPES = frozenset(
    {video_public_sort_requested_v1.EVENT_TYPE, video_public_availability_requested_v1.EVENT_TYPE}
)


@plugin(
    name=WORKER_NAME,
    description="Sorts a public video by kind, topic and level, and reports whether it can be shown.",
    config=VideoPublicSortConfig,
    status=SupportStatus.INCUBATING,
    capabilities=frozenset({"inbox", "backend-client"}),
)
class VideoPublicSortWorker(WorkerDefinition):
    def build(self, worker_config: JsonObject, ctx: WorkerContext) -> WorkerParts:
        config = VideoPublicSortConfig.model_validate(worker_config)
        # Fails fast with a ConfigurationError (exit 78) when the backend credentials are missing.
        client = TrellisClient.from_env()
        availability = build_lookup(
            config.sources,
            SavedKeys(client.caption_source),
            CallBudget(client.caption_source),
        )
        # Loaded here so the worker is not ready before it can sort.
        sorter = VideoSorter(
            VideoClassifier(
                SentenceTransformerEmbedder(config.model, config.model_revision),
                kind_margin=config.kind_margin,
                topic_margin=config.topic_margin,
            ),
            LevelEstimator(WordfreqVocabulary()),
            LangidDetector(),
        )

        def close() -> None:
            availability.close()
            client.close()

        if ctx.database_url is not None:
            return self._postgres(ctx.database_url, ctx, sorter, availability, client, close)
        inbox = InMemoryInboxGuard(ctx.settings.consumer_name)
        return WorkerParts(
            event_types=_EVENT_TYPES,
            action=self._action(inbox, ctx, sorter, availability, client),
            close=close,
        )

    @staticmethod
    def _action[TxT](
        inbox: InboxGuard[TxT],
        ctx: WorkerContext,
        sorter: VideoSorter,
        availability: AvailabilityLookup,
        client: TrellisClient,
    ) -> SortPublicVideo[TxT]:
        sink = SdkGroupSink(client.public_video, sorter.margins)
        return SortPublicVideo(inbox, sorter, availability, sink, ctx.report)

    @staticmethod
    def _postgres(
        dsn: SecretStr,
        ctx: WorkerContext,
        sorter: VideoSorter,
        availability: AvailabilityLookup,
        client: TrellisClient,
        close_clients: Callable[[], None],
    ) -> WorkerParts:
        # Imported lazily: psycopg is only installed with the postgres extra.
        from trellis_events.inbox.postgres import PostgresInboxGuard

        inbox = PostgresInboxGuard.connect(dsn, ctx.settings.consumer_name)

        def close() -> None:
            inbox.close()
            close_clients()

        return WorkerParts(
            event_types=_EVENT_TYPES,
            action=VideoPublicSortWorker._action(inbox, ctx, sorter, availability, client),
            ready=inbox.check,
            close=close,
        )
