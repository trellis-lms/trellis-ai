"""The body that leaves: contract names, and nothing filled in that the worker does not know."""

from typing import cast

from trellis_embedding.video_public_sort.availability.base import Availability
from trellis_embedding.video_public_sort.model import (
    Classification,
    Outcome,
    Score,
    SortedVideo,
    VideoKind,
)
from trellis_embedding.video_public_sort.sink import SdkGroupSink
from trellis_sdk.generated.models.common import Privacy, Topic
from trellis_sdk.generated.models.public_video import RecordVideoGroupsRequest
from trellis_sdk.generated.resources.public_video import PublicVideoResource


class _Resource:
    def __init__(self) -> None:
        self.bodies: list[dict[str, object]] = []

    def record_video_groups(self, video_id: str, body: RecordVideoGroupsRequest) -> None:
        self.bodies.append(body.model_dump(mode="json", by_alias=True, exclude_none=True))


def test_only_what_is_known_is_sent() -> None:
    resource = _Resource()
    sink = SdkGroupSink(cast(PublicVideoResource, resource), (0.1, 0.11))

    found = Classification(
        Outcome.GUESSED,
        kinds=(Score(VideoKind.NEWS, 0.5),),
        topics=(Score(Topic.LAW, 0.41234), Score(Topic.WORK, 0.37)),
        characters=400,
    )
    sink.send("dQw4w9WgXcQ", SortedVideo(found, spoken_language="it"), None)
    sink.send(
        "dQw4w9WgXcQ",
        SortedVideo(Classification(Outcome.NOT_SORTABLE)),
        Availability(Privacy.UNLISTED, None, True),
    )

    margins = {"topicMargin": 0.1, "kindMargin": 0.11}
    assert resource.bodies == [
        {
            "kind": "NEWS",
            "topic": "LAW",
            "spokenLanguage": "it",
            "outcome": "GUESSED",
            "detail": {
                "topics": [{"value": "LAW", "score": 0.412}, {"value": "WORK", "score": 0.37}],
                "kinds": [{"value": "NEWS", "score": 0.5}],
                "characters": 400,
                "titleOnly": False,
                **margins,
            },
        },
        {
            "availability": {"privacy": "UNLISTED", "ageRestricted": True},
            "outcome": "NOT_SORTABLE",
            "detail": {"topics": [], "kinds": [], "characters": 0, "titleOnly": False, **margins},
        },
    ]
