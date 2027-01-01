"""The video to sort and the answer."""

from dataclasses import dataclass
from enum import StrEnum

from trellis_sdk.generated.models.common import Level, Topic


class VideoKind(StrEnum):
    """The backend's kinds; animation counts as a story."""

    TALK = "TALK"
    INTERVIEW = "INTERVIEW"
    NEWS = "NEWS"
    VLOG = "VLOG"
    LESSON = "LESSON"
    STORY = "STORY"
    SONG = "SONG"


class Outcome(StrEnum):
    """How an attempt ended, in the backend's words; a failed one is reported on its own."""

    #: The kind and the topic each led clearly.
    SORTED = "SORTED"
    #: At least one of them is only the closest answer.
    GUESSED = "GUESSED"
    #: No title and no usable speech.
    NOT_SORTABLE = "NOT_SORTABLE"


@dataclass(frozen=True, slots=True)
class Score[T]:
    answer: T
    value: float


@dataclass(frozen=True, slots=True)
class Classification:
    outcome: Outcome
    #: Best first; empty when there was nothing to read.
    kinds: tuple[Score[VideoKind], ...] = ()
    topics: tuple[Score[Topic], ...] = ()
    #: Speech there was to read, sound cues left out.
    characters: int = 0
    #: Too little speech, so the title and channel alone were read.
    title_only: bool = False

    @property
    def kind(self) -> VideoKind | None:
        return self.kinds[0].answer if self.kinds else None

    @property
    def topic(self) -> Topic | None:
        return self.topics[0].answer if self.topics else None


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
    """The level is ``None`` when it was not clear."""

    classification: Classification
    level: Level | None = None
    #: Base language subtag of what is spoken.
    spoken_language: str | None = None
