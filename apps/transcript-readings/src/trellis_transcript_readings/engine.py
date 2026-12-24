"""The seam between the worker and the languages it can read."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Final, Protocol

from trellis_transcript_readings.model import Line

# The same tags as the backend: a region is fine, a script subtag such as ja-Latn is not Japanese
# text, and zh-TW, zh-Hant and zh-HK are Traditional or may be Cantonese.
_JAPANESE_TAG: Final = re.compile(r"ja(-([a-z]{2}|[0-9]{3}))?", re.IGNORECASE)
_SIMPLIFIED_CHINESE_TAGS: Final = frozenset({"zh", "zh-cn", "zh-hans", "zh-sg"})


class UnsupportedScriptError(Exception):
    """The text is in a script that has no readings."""


class ReadingEngine(Protocol):
    def read(self, texts: Sequence[str]) -> tuple[Line, ...]:
        """One line of pieces for each text of a transcript, in order.

        Raises :class:`UnsupportedScriptError` when the transcript is in a script it cannot read.
        """
        ...


@dataclass(frozen=True)
class EngineRegistry:
    japanese: Callable[[], ReadingEngine]
    simplified_chinese: Callable[[], ReadingEngine]

    def engine_for(self, language: str) -> ReadingEngine | None:
        if _JAPANESE_TAG.fullmatch(language):
            return self.japanese()
        if language.lower() in _SIMPLIFIED_CHINESE_TAGS:
            return self.simplified_chinese()
        return None


def _japanese() -> ReadingEngine:
    # Imported here so that the dictionary is loaded only when a transcript needs it.
    from trellis_transcript_readings.japanese.engine import JapaneseEngine

    return JapaneseEngine()


def _simplified_chinese() -> ReadingEngine:
    from trellis_transcript_readings.chinese.engine import SimplifiedChineseEngine

    return SimplifiedChineseEngine()


def default_engine_registry() -> EngineRegistry:
    return EngineRegistry(japanese=cache(_japanese), simplified_chinese=cache(_simplified_chinese))
