"""Wires the ``video-public-sort`` consumer around the shared model."""

from collections.abc import Callable

from pydantic import SecretStr

from trellis_core.env_vars import get_settings
from trellis_embedding.config import EmbeddingConfig
from trellis_embedding.embedder import Embedder
from trellis_embedding.video_public_sort.action import SortPublicVideo
from trellis_embedding.video_public_sort.availability.registry import (
    AvailabilityLookup,
    SavedKeys,
    build_lookup,
)
from trellis_embedding.video_public_sort.classifier import VideoClassifier
from trellis_embedding.video_public_sort.language import LangidDetector
from trellis_embedding.video_public_sort.level import LevelEstimator, WordfreqVocabulary
from trellis_embedding.video_public_sort.sink import SdkGroupSink
from trellis_embedding.video_public_sort.sorter import VideoSorter
from trellis_events.generated import (
    video_public_availability_requested_v1,
    video_public_sort_requested_v1,
)
from trellis_events.inbox.base import InboxGuard
from trellis_events.inbox.memory import InMemoryInboxGuard
from trellis_events.worker import WorkerContext, WorkerParts
from trellis_sdk.client import TrellisClient
from trellis_sdk.spend import CallBudget

_EVENT_TYPES = frozenset(
    {video_public_sort_requested_v1.EVENT_TYPE, video_public_availability_requested_v1.EVENT_TYPE}
)


def build_video_public_sort(
    config: EmbeddingConfig, ctx: WorkerContext, embedder: Embedder
) -> WorkerParts:
    # Fails fast with a ConfigurationError (exit 78) when the backend credentials are missing.
    client = TrellisClient.from_env(get_settings().video_public_sort_delegated_user_id)
    availability = build_lookup(
        config.sources,
        SavedKeys(client.caption_source),
        CallBudget(client.caption_source),
    )
    sorter = VideoSorter(
        VideoClassifier(embedder, kind_margin=config.kind_margin, topic_margin=config.topic_margin),
        LevelEstimator(WordfreqVocabulary()),
        LangidDetector(),
    )

    def close() -> None:
        availability.close()
        client.close()

    if ctx.database_url is not None:
        return _postgres(ctx.database_url, ctx, sorter, availability, client, close)
    inbox = InMemoryInboxGuard(ctx.settings.consumer_name)
    return WorkerParts(
        event_types=_EVENT_TYPES,
        action=_action(inbox, ctx, sorter, availability, client),
        close=close,
    )


def _action[TxT](
    inbox: InboxGuard[TxT],
    ctx: WorkerContext,
    sorter: VideoSorter,
    availability: AvailabilityLookup,
    client: TrellisClient,
) -> SortPublicVideo[TxT]:
    sink = SdkGroupSink(client.public_video, sorter.margins)
    return SortPublicVideo(inbox, sorter, availability, sink, ctx.report)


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
        action=_action(inbox, ctx, sorter, availability, client),
        ready=inbox.check,
        close=close,
    )
