"""Delivering the groups through the generated SDK resource."""

from typing import Protocol

from trellis_sdk.generated.models.public_video import RecordVideoGroupsRequest
from trellis_sdk.generated.resources.public_video import PublicVideoResource
from trellis_video_public_sort.availability.base import Availability
from trellis_video_public_sort.model import SortedVideo


class GroupSink(Protocol):
    def send(self, video_id: str, result: SortedVideo, availability: Availability | None) -> None:
        """Idempotent on the backend. A missing group clears the stored one."""
        ...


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
                "availability": None
                if availability is None
                else {
                    "privacy": availability.privacy,
                    "embeddable": availability.embeddable,
                    "ageRestricted": availability.age_restricted,
                },
            }
        )
        self._resource.record_video_groups(video_id, body)
