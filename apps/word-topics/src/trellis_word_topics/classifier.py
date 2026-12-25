"""Sorts a word by how close it is to each topic description."""

from collections.abc import Sequence
from typing import Protocol

from trellis_word_topics.constants import MAX_SUGGESTIONS
from trellis_word_topics.model import SavedWord, SortedWord
from trellis_word_topics.topics import TOPIC_DESCRIPTIONS

_WITH_SENTENCE = (
    "Instruct: Given a vocabulary word with its meaning and an example sentence, "
    "retrieve the topic the word belongs to\nQuery:"
)
_WORD_ALONE = (
    "Instruct: Given a vocabulary word with its meaning, retrieve the topic the word belongs to\n"
    "Query:"
)


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        """One vector of length 1 for each text."""
        ...


class TopicClassifier:
    """The score of a topic is the mean of two similarities: with the sentence, which tells the
    senses of a word apart, and without it, because a caption line is often about something else
    than the word in it.
    """

    def __init__(self, embedder: Embedder, *, not_clear_margin: float) -> None:
        self._embedder = embedder
        self._margin = not_clear_margin
        self._topics = tuple(TOPIC_DESCRIPTIONS)
        self._descriptions = embedder.embed([TOPIC_DESCRIPTIONS[topic] for topic in self._topics])

    def classify(self, word: SavedWord) -> SortedWord:
        meaning = word.meaning.strip()
        alone = f"{word.surface} ({meaning})" if meaning else word.surface
        queries = self._embedder.embed(
            [f"{_WITH_SENTENCE}{alone}. {word.sentence}", f"{_WORD_ALONE}{alone}"]
        )
        scores = [
            sum(_dot(query, description) for query in queries) / len(queries)
            for description in self._descriptions
        ]
        ranked = sorted(zip(scores, self._topics, strict=True), key=lambda row: -row[0])
        if ranked[0][0] - ranked[1][0] >= self._margin:
            return SortedWord(ranked[0][1])
        return SortedWord(None, tuple(topic for _, topic in ranked[:MAX_SUGGESTIONS]))


def _dot(left: Sequence[float], right: Sequence[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))
