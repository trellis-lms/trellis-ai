"""Plugin entry point (``trellis.workers`` -> ``word-topics``)."""

from collections.abc import Callable

from pydantic import SecretStr

from trellis_core.json_types import JsonObject
from trellis_core.plugins import SupportStatus, plugin
from trellis_events.generated.review_word_saved_v1 import EVENT_TYPE
from trellis_events.inbox.base import InboxGuard
from trellis_events.inbox.memory import InMemoryInboxGuard
from trellis_events.worker import WorkerContext, WorkerDefinition, WorkerParts
from trellis_sdk.client import TrellisClient
from trellis_word_topics.action import SortWord
from trellis_word_topics.classifier import TopicClassifier
from trellis_word_topics.config import WordTopicsConfig
from trellis_word_topics.constants import WORKER_NAME
from trellis_word_topics.embedder import SentenceTransformerEmbedder
from trellis_word_topics.sink import SdkTopicSink


@plugin(
    name=WORKER_NAME,
    description="Sorts a saved word into one of the fixed review topics.",
    config=WordTopicsConfig,
    status=SupportStatus.INCUBATING,
    capabilities=frozenset({"inbox", "backend-client"}),
)
class WordTopicsWorker(WorkerDefinition):
    def build(self, worker_config: JsonObject, ctx: WorkerContext) -> WorkerParts:
        config = WordTopicsConfig.model_validate(worker_config)
        # Fails fast with a ConfigurationError (exit 78) when the backend credentials are missing.
        client = TrellisClient.from_env()
        # Loaded here so the worker is not ready before it can sort.
        classifier = TopicClassifier(
            SentenceTransformerEmbedder(config.model, config.model_revision),
            not_clear_margin=config.not_clear_margin,
        )
        if ctx.database_url is not None:
            return self._postgres(ctx.database_url, ctx, classifier, client, client.close)
        inbox = InMemoryInboxGuard(ctx.settings.consumer_name)
        return WorkerParts(
            event_types=frozenset({EVENT_TYPE}),
            action=self._action(inbox, ctx, classifier, client),
            close=client.close,
        )

    @staticmethod
    def _action[TxT](
        inbox: InboxGuard[TxT],
        ctx: WorkerContext,
        classifier: TopicClassifier,
        client: TrellisClient,
    ) -> SortWord[TxT]:
        return SortWord(inbox, classifier, SdkTopicSink(client.review_card), ctx.report)

    @staticmethod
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
            action=WordTopicsWorker._action(inbox, ctx, classifier, client),
            ready=inbox.check,
            close=close,
        )
