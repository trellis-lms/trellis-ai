"""Wires the ``word-topics`` consumer around the shared model."""

from collections.abc import Callable

from pydantic import SecretStr

from trellis_core.env_vars import get_settings
from trellis_embedding.config import EmbeddingConfig
from trellis_embedding.embedder import Embedder
from trellis_embedding.word_topics.action import SortWord
from trellis_embedding.word_topics.classifier import TopicClassifier
from trellis_embedding.word_topics.sink import SdkTopicSink
from trellis_events.generated.review_word_saved_v1 import EVENT_TYPE
from trellis_events.inbox.base import InboxGuard
from trellis_events.inbox.memory import InMemoryInboxGuard
from trellis_events.worker import WorkerContext, WorkerParts
from trellis_sdk.client import TrellisClient


def build_word_topics(
    config: EmbeddingConfig, ctx: WorkerContext, embedder: Embedder
) -> WorkerParts:
    # Fails fast with a ConfigurationError (exit 78) when the backend credentials are missing.
    client = TrellisClient.from_env(get_settings().word_topics_delegated_user_id)
    classifier = TopicClassifier(embedder, not_clear_margin=config.not_clear_margin)
    if ctx.database_url is not None:
        return _postgres(ctx.database_url, ctx, classifier, client, client.close)
    inbox = InMemoryInboxGuard(ctx.settings.consumer_name)
    return WorkerParts(
        event_types=frozenset({EVENT_TYPE}),
        action=_action(inbox, ctx, classifier, client),
        close=client.close,
    )


def _action[TxT](
    inbox: InboxGuard[TxT],
    ctx: WorkerContext,
    classifier: TopicClassifier,
    client: TrellisClient,
) -> SortWord[TxT]:
    return SortWord(inbox, classifier, SdkTopicSink(client.review_card), ctx.report)


def _postgres(
    dsn: SecretStr,
    ctx: WorkerContext,
    classifier: TopicClassifier,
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
        action=_action(inbox, ctx, classifier, client),
        ready=inbox.check,
        close=close,
    )
