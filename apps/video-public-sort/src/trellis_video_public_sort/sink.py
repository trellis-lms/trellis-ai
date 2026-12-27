"""Delivering groups and availability through the generated SDK resource."""

from typing import Protocol

from trellis_sdk.generated.models.public_video import (
    AvailabilityRequest,
    RecordVideoGroupsRequest,
)
from trellis_sdk.generated.resources.public_video import PublicVideoResource
from trellis_video_public_sort.availability.base import Availability
from trellis_video_public_sort.model import SortedVideo


class GroupSink(Protocol):
    def send(self, video_id: str, result: SortedVideo, availability: Availability | None) -> None:
        """Idempotent on the backend. A missing group clears the stored one."""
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


class SdkGroupSink:
    def __init__(self, resource: PublicVideoResource) -> None:
        self._resource = resource

    def send(self, video_id: str, result: SortedVideo, availability: Availability | None) -> None:
        # Validating through the generated model keeps the body in step with the OpenAPI contract.
        body = RecordVideoGroupsRequest.model_validate(
            {
                "kind": result.kind,
                "topic": result.topic,
                "level": result.level,
                "spokenLanguage": result.spoken_language,
                "availability": None if availability is None else _availability_body(availability),
            }
        )
        self._resource.record_video_groups(video_id, body)

    def send_availability(self, video_id: str, availability: Availability) -> None:
        body = AvailabilityRequest.model_validate(_availability_body(availability))
        self._resource.record_video_availability(video_id, body)

    def defer_availability(self, video_id: str) -> None:
        self._resource.defer_video_availability(video_id)
