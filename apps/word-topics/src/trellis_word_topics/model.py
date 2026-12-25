"""The word to sort and the answer."""

from dataclasses import dataclass

from trellis_sdk.generated.models.common import Topic


@dataclass(frozen=True, slots=True)
class SavedWord:
    surface: str
    #: Empty while the learner's card has none.
    meaning: str
    sentence: str


@dataclass(frozen=True, slots=True)
class SortedWord:
    """A topic, or none with up to two likely ones."""

    topic: Topic | None
    suggestions: tuple[Topic, ...] = ()
