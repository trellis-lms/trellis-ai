"""Level of a video from how fast it is spoken and how rare its words are."""

import importlib
from typing import Protocol, cast

from trellis_core.errors import ConfigurationError
from trellis_embedding.video_public_sort.constants import (
    ADVANCED_LEVEL,
    ADVANCED_MIN_RARE_SHARE,
    ADVANCED_MIN_WORDS_PER_MINUTE,
    COMMON_WORDS,
    LEVEL_LANGUAGES,
    MIN_LEVEL_WORDS,
    MS_PER_MINUTE,
)
from trellis_embedding.video_public_sort.model import VideoToSort
from trellis_embedding.video_public_sort.text import spoken_text
from trellis_sdk.generated.models.common import Level


class Vocabulary(Protocol):
    def words(self, text: str, language: str) -> list[str]: ...

    def common(self, language: str, count: int) -> frozenset[str]:
        """The most frequent words of the language."""
        ...


class LevelEstimator:
    """Both signals must agree. Neither told the lower levels apart on real videos, so only fast
    speech with enough rare words gets a level.
    """

    def __init__(self, vocabulary: Vocabulary) -> None:
        self._vocabulary = vocabulary

    def estimate(self, video: VideoToSort) -> Level | None:
        language = video.language.split("-", 1)[0].lower()
        if language not in LEVEL_LANGUAGES or video.sample_end_ms <= 0:
            return None
        words = self._vocabulary.words(spoken_text(video.text), language)
        if len(words) < MIN_LEVEL_WORDS:
            return None
        per_minute = len(words) * MS_PER_MINUTE / video.sample_end_ms
        common = self._vocabulary.common(language, COMMON_WORDS)
        rare_share = sum(word not in common for word in words) / len(words)
        if per_minute >= ADVANCED_MIN_WORDS_PER_MINUTE and rare_share >= ADVANCED_MIN_RARE_SHARE:
            return ADVANCED_LEVEL
        return None


class _Wordfreq(Protocol):
    def tokenize(self, text: str, lang: str) -> list[str]: ...

    def top_n_list(self, lang: str, n: int) -> list[str]: ...


class WordfreqVocabulary:
    def __init__(self) -> None:
        try:
            library = importlib.import_module("wordfreq")
        except ImportError as missing:
            raise ConfigurationError(
                "the word lists are not installed: add the 'model' extra of trellis-embedding"
            ) from missing
        self._library = cast(_Wordfreq, library)

    def words(self, text: str, language: str) -> list[str]:
        return [word for word in self._library.tokenize(text, language) if not word.isdigit()]

    def common(self, language: str, count: int) -> frozenset[str]:
        return frozenset(self._library.top_n_list(language, count))
