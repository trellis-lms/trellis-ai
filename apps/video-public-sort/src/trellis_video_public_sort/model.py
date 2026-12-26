"""The video to sort and the answer."""

from dataclasses import dataclass
from enum import StrEnum

from trellis_sdk.generated.models.common import Topic
from trellis_sdk.generated.models.public_video import Level


class VideoKind(StrEnum):
    """The backend's kinds; animation counts as a story."""

    TALK = "TALK"
    INTERVIEW = "INTERVIEW"
    NEWS = "NEWS"
    VLOG = "VLOG"
    LESSON = "LESSON"
    STORY = "STORY"
    SONG = "SONG"


@dataclass(frozen=True, slots=True)
class VideoToSort:
    video_id: str
    #: Language of the caption track, which for an uploaded track can be a translation.
    language: str
    manual_captions: bool
    title: str
    channel: str
    text: str
    #: Where the last caption of the sample ends.
    sample_end_ms: int


@dataclass(frozen=True, slots=True)
class SortedVideo:
    """A group is ``None`` when it was not clear."""

    kind: VideoKind | None = None
    topic: Topic | None = None
    level: Level | None = None
    #: Base language subtag of what is spoken.
    spoken_language: str | None = None
