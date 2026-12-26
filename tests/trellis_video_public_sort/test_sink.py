"""The body that leaves: contract names, and nothing filled in that the worker does not know."""

from typing import cast

from trellis_sdk.generated.models.common import Privacy, Topic
from trellis_sdk.generated.models.public_video import RecordVideoGroupsRequest
from trellis_sdk.generated.resources.public_video import PublicVideoResource
from trellis_video_public_sort.availability.base import Availability
from trellis_video_public_sort.model import SortedVideo, VideoKind
from trellis_video_public_sort.sink import SdkGroupSink


class _Resource:
    def __init__(self) -> None:
        self.bodies: list[dict[str, object]] = []

    def record_video_groups(self, video_id: str, body: RecordVideoGroupsRequest) -> None:
        self.bodies.append(body.model_dump(mode="json", by_alias=True, exclude_none=True))


def test_only_what_is_known_is_sent() -> None:
    resource = _Resource()
    sink = SdkGroupSink(cast(PublicVideoResource, resource))

    sink.send("dQw4w9WgXcQ", SortedVideo(VideoKind.NEWS, Topic.LAW, spoken_language="it"), None)
    sink.send("dQw4w9WgXcQ", SortedVideo(), Availability(Privacy.UNLISTED, None, True))

    assert resource.bodies == [
        {"kind": "NEWS", "topic": "LAW", "spokenLanguage": "it"},
        {"availability": {"privacy": "UNLISTED", "ageRestricted": True}},
    ]
