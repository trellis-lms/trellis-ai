"""The action: sort a saved word once per event and report its topic."""

from trellis_core.errors import PermanentError
from trellis_core.logs import get_logger
from trellis_embedding.word_topics.classifier import TopicClassifier
from trellis_embedding.word_topics.model import SavedWord
from trellis_embedding.word_topics.sink import TopicSink
from trellis_events.generated.review_word_saved_v1 import ReviewWordSavedV1
from trellis_events.inbox.base import InboxGuard
from trellis_events.pipeline.model import InboundEvent
from trellis_events.pipeline.settings import PipelineReport
from trellis_sdk.errors import NotFoundError

_log = get_logger(__name__)


class SortWord[TxT]:
    def __init__(
        self,
        inbox: InboxGuard[TxT],
        classifier: TopicClassifier,
        sink: TopicSink,
        report: PipelineReport,
    ) -> None:
        self._inbox = inbox
        self._classifier = classifier
        self._sink = sink
        self._report = report

    def act(self, event: InboundEvent) -> None:
        payload = event.payload
        if not isinstance(payload, ReviewWordSavedV1):
            raise PermanentError(f"unexpected payload {type(payload).__name__}")
        envelope = event.envelope
        with self._inbox.transaction(envelope.event_id, envelope.correlation_id) as tx:
            if tx is None:
                self._report.increment("duplicates")
                _log.info("duplicate delivery skipped")
                return
            result = self._classifier.classify(
                SavedWord(payload.surface, payload.meaning, payload.sentence)
            )
            try:
                applied = self._sink.send(payload.card_id, result)
            except NotFoundError:
                # The learner removed the word before it was sorted.
                _log.info("card is gone, nothing to sort", card_id=payload.card_id)
                return
            _log.info(
                "word sorted",
                card_id=payload.card_id,
                topic=result.topic.value if result.topic else None,
                applied=applied,
            )
