"""Delivering groups and availability through the generated SDK resource."""

from collections.abc import Sequence
from typing import Protocol

from trellis_embedding.video_public_sort.availability.base import Availability
from trellis_embedding.video_public_sort.model import Score, SortedVideo
from trellis_sdk.generated.models.public_video import (
    AvailabilityRequest,
    RecordSortFailureRequest,
    RecordVideoGroupsRequest,
)
from trellis_sdk.generated.resources.public_video import PublicVideoResource


class GroupSink(Protocol):
    def send(self, video_id: str, result: SortedVideo, availability: Availability | None) -> None:
        """Idempotent on the backend. A missing group clears the stored one, unless an admin set
        it.
        """
        ...

    def send_failure(self, video_id: str, error_class: str) -> None:
        """Records that an attempt ended in an error; the groups stay."""
        ...

    def send_availability(self, video_id: str, availability: Availability) -> None:
        """Writes availability and nothing else; an unknown value keeps the stored one."""
        ...

    def defer_availability(self, video_id: str) -> None:
        """The check was not made; the backend asks again the next day."""
        ...


def _availability_body(availability: Availability) -> dict[str, object]:
    return {
        "privacy": availability.privacy,
        "embeddable": availability.embeddable,
        "ageRestricted": availability.age_restricted,
    }


def _scores[T: str](scores: Sequence[Score[T]]) -> list[dict[str, object]]:
    return [{"value": score.answer, "score": round(score.value, 3)} for score in scores]


class SdkGroupSink:
    def __init__(self, resource: PublicVideoResource, margins: tuple[float, float]) -> None:
        self._resource = resource
        self._topic_margin, self._kind_margin = margins

    def send(self, video_id: str, result: SortedVideo, availability: Availability | None) -> None:
        found = result.classification
        # Validating through the generated model keeps the body in step with the OpenAPI contract.
        body = RecordVideoGroupsRequest.model_validate(
            {
                "kind": found.kind,
                "topic": found.topic,
                "level": result.level,
                "spokenLanguage": result.spoken_language,
                "availability": None if availability is None else _availability_body(availability),
                "outcome": found.outcome,
                "detail": {
                    "topics": _scores(found.topics),
                    "kinds": _scores(found.kinds),
                    "topicMargin": self._topic_margin,
                    "kindMargin": self._kind_margin,
                    "characters": found.characters,
                    "titleOnly": found.title_only,
                },
            }
        )
        self._resource.record_video_groups(video_id, body)

    def send_failure(self, video_id: str, error_class: str) -> None:
        body = RecordSortFailureRequest.model_validate({"errorClass": error_class})
        self._resource.record_video_sort_failure(video_id, body)

    def send_availability(self, video_id: str, availability: Availability) -> None:
        body = AvailabilityRequest.model_validate(_availability_body(availability))
        self._resource.record_video_availability(video_id, body)

    def defer_availability(self, video_id: str) -> None:
        self._resource.defer_video_availability(video_id)
