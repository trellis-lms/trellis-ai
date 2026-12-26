"""Sorts a video by how close it is to each kind and topic description."""

from collections.abc import Sequence
from typing import Final

from trellis_sdk.generated.models.common import Topic
from trellis_video_public_sort.constants import CLASSIFIED_CHARS, MIN_TEXT_CHARS
from trellis_video_public_sort.embedder import Embedder
from trellis_video_public_sort.kinds import KIND_DESCRIPTIONS
from trellis_video_public_sort.model import VideoKind, VideoToSort
from trellis_video_public_sort.text import spoken_text
from trellis_video_public_sort.topics import TOPIC_DESCRIPTIONS

_KIND_TASK: Final = (
    "Instruct: Given the title and the opening words of a video, retrieve the kind of video it is\n"
    "Query:"
)
_TOPIC_TASK: Final = (
    "Instruct: Given the title and the opening words of a video, retrieve the topic the video is "
    "about\nQuery:"
)


class VideoClassifier:
    """A score is the mean of two similarities: with the title and opening words, and with the title
    alone, which names the kind more often than the first minutes of speech do.
    """

    def __init__(self, embedder: Embedder, *, kind_margin: float, topic_margin: float) -> None:
        self._embedder = embedder
        self._kind_margin = kind_margin
        self._topic_margin = topic_margin
        self._kinds = tuple(KIND_DESCRIPTIONS)
        self._topics = tuple(TOPIC_DESCRIPTIONS)
        self._kind_vectors = embedder.embed([KIND_DESCRIPTIONS[kind] for kind in self._kinds])
        self._topic_vectors = embedder.embed([TOPIC_DESCRIPTIONS[topic] for topic in self._topics])

    def classify(self, video: VideoToSort) -> tuple[VideoKind | None, Topic | None]:
        said = spoken_text(video.text)
        # The margins were measured on videos with a title and real speech.
        if not video.title.strip() or len(said) < MIN_TEXT_CHARS:
            return None, None
        head = f"Title: {video.title}\nChannel: {video.channel}\n"
        full = head + said[:CLASSIFIED_CHARS]
        kind_queries = self._embedder.embed([_KIND_TASK + full, _KIND_TASK + head])
        topic_queries = self._embedder.embed([_TOPIC_TASK + full, _TOPIC_TASK + head])
        return (
            _clear(self._kinds, self._kind_vectors, kind_queries, self._kind_margin),
            _clear(self._topics, self._topic_vectors, topic_queries, self._topic_margin),
        )


def _clear[T](
    answers: Sequence[T],
    descriptions: Sequence[Sequence[float]],
    queries: Sequence[Sequence[float]],
    margin: float,
) -> T | None:
    scores = [
        sum(_dot(query, description) for query in queries) / len(queries)
        for description in descriptions
    ]
    ranked = sorted(zip(scores, answers, strict=True), key=lambda row: -row[0])
    return ranked[0][1] if ranked[0][0] - ranked[1][0] >= margin else None


def _dot(left: Sequence[float], right: Sequence[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))
