"""Sorts a video by how close it is to each kind and topic description."""

from collections.abc import Sequence
from typing import Final

from trellis_embedding.embedder import Embedder
from trellis_embedding.video_public_sort.constants import (
    CLASSIFIED_CHARS,
    MIN_TEXT_CHARS,
    SCORES_REPORTED,
)
from trellis_embedding.video_public_sort.kinds import KIND_DESCRIPTIONS
from trellis_embedding.video_public_sort.model import (
    Classification,
    Outcome,
    Score,
    VideoKind,
    VideoToSort,
)
from trellis_embedding.video_public_sort.text import spoken_text
from trellis_embedding.video_public_sort.topics import TOPIC_DESCRIPTIONS
from trellis_sdk.generated.models.common import Topic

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

    The closest kind and topic are always the answer. The margins only tell a sure one from a guess.
    """

    def __init__(self, embedder: Embedder, *, kind_margin: float, topic_margin: float) -> None:
        self._embedder = embedder
        self.kind_margin = kind_margin
        self.topic_margin = topic_margin
        self._kinds = tuple(KIND_DESCRIPTIONS)
        self._topics = tuple(TOPIC_DESCRIPTIONS)
        self._kind_vectors = embedder.embed([KIND_DESCRIPTIONS[kind] for kind in self._kinds])
        self._topic_vectors = embedder.embed([TOPIC_DESCRIPTIONS[topic] for topic in self._topics])

    def classify(self, video: VideoToSort) -> Classification:
        said = spoken_text(video.text)
        has_title = bool(video.title.strip())
        has_speech = len(said) >= MIN_TEXT_CHARS
        if not has_title and not has_speech:
            return Classification(Outcome.NOT_SORTABLE, characters=len(said))
        head = f"Title: {video.title}\nChannel: {video.channel}\n"
        texts = [head + said[:CLASSIFIED_CHARS], head] if has_speech else [head]
        kinds = self._ranked(_KIND_TASK, texts, self._kinds, self._kind_vectors)
        topics = self._ranked(_TOPIC_TASK, texts, self._topics, self._topic_vectors)
        # The margins were measured on videos with both a title and real speech.
        is_sure = (
            has_title
            and has_speech
            and _lead(kinds) >= self.kind_margin
            and _lead(topics) >= self.topic_margin
        )
        return Classification(
            Outcome.SORTED if is_sure else Outcome.GUESSED,
            kinds=tuple(kinds[:SCORES_REPORTED]),
            topics=tuple(topics[:SCORES_REPORTED]),
            characters=len(said),
            title_only=not has_speech,
        )

    def _ranked[T: (VideoKind, Topic)](
        self,
        task: str,
        texts: Sequence[str],
        answers: Sequence[T],
        descriptions: Sequence[Sequence[float]],
    ) -> list[Score[T]]:
        queries = self._embedder.embed([task + text for text in texts])
        scores = [
            Score(answer, sum(_dot(query, description) for query in queries) / len(queries))
            for answer, description in zip(answers, descriptions, strict=True)
        ]
        return sorted(scores, key=lambda score: -score.value)


def _lead[T](ranked: Sequence[Score[T]]) -> float:
    return ranked[0].value - ranked[1].value


def _dot(left: Sequence[float], right: Sequence[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))
