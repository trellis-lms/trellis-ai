"""Plugin entry point (``trellis.workers`` -> ``embedding``): the consumers that share one model."""

from collections.abc import Mapping

from trellis_core.json_types import JsonObject
from trellis_core.plugins import SupportStatus, plugin
from trellis_embedding.config import EmbeddingConfig
from trellis_embedding.constants import WORKER_NAME
from trellis_embedding.embedder import SentenceTransformerEmbedder
from trellis_embedding.video_public_sort.constants import CONSUMER_NAME as VIDEO_PUBLIC_SORT
from trellis_embedding.video_public_sort.consumer import build_video_public_sort
from trellis_embedding.word_topics.constants import CONSUMER_NAME as WORD_TOPICS
from trellis_embedding.word_topics.consumer import build_word_topics
from trellis_events.worker import SharedWorkerDefinition, WorkerContext, WorkerParts


@plugin(
    name=WORKER_NAME,
    description="Sorts saved words into review topics and public videos by kind, topic and level.",
    config=EmbeddingConfig,
    status=SupportStatus.INCUBATING,
    capabilities=frozenset({"inbox", "backend-client"}),
)
class EmbeddingWorker(SharedWorkerDefinition):
    consumer_names = (WORD_TOPICS, VIDEO_PUBLIC_SORT)

    def build_consumers(
        self, worker_config: JsonObject, contexts: Mapping[str, WorkerContext]
    ) -> Mapping[str, WorkerParts]:
        config = EmbeddingConfig.model_validate(worker_config)
        # One copy for the whole process, loaded here so it is not ready before it can sort.
        embedder = SentenceTransformerEmbedder(config.model, config.model_revision)
        return {
            WORD_TOPICS: build_word_topics(config, contexts[WORD_TOPICS], embedder),
            VIDEO_PUBLIC_SORT: build_video_public_sort(
                config, contexts[VIDEO_PUBLIC_SORT], embedder
            ),
        }
