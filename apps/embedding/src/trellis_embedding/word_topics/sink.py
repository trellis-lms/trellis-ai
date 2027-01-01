"""Delivering the topic through the generated SDK resource."""

from typing import Protocol

from trellis_embedding.word_topics.model import SortedWord
from trellis_sdk.generated.models.review_card import RecordWordTopicRequest
from trellis_sdk.generated.resources.review_card import ReviewCardResource


class TopicSink(Protocol):
    def send(self, card_id: str, result: SortedWord) -> bool:
        """Idempotent on the backend. False when the learner's own choice was kept."""
        ...


class SdkTopicSink:
    def __init__(self, resource: ReviewCardResource) -> None:
        self._resource = resource

    def send(self, card_id: str, result: SortedWord) -> bool:
        # Validating through the generated model keeps the body in step with the OpenAPI contract.
        body = RecordWordTopicRequest.model_validate(
            {"topic": result.topic, "suggestions": list(result.suggestions)}
        )
        return self._resource.record_word_topic(card_id, body).applied
