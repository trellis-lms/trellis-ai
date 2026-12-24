"""pypinyin over a whole line: the reading of each Chinese character and the words they sit in.

Only runs of Chinese characters are handed to pypinyin, so every result belongs to one character
whatever else the line holds.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from pypinyin import Style, lazy_pinyin
from pypinyin.constants import PHRASES_DICT
from pypinyin.core import Pinyin

HAN: Final = re.compile(r"[㐀-鿿豈-﫿\U00020000-\U0003134f]")
_HAN_RUN: Final = re.compile(HAN.pattern + "+")
_segmenter = Pinyin()


@dataclass(frozen=True, slots=True)
class LineLookup:
    syllables: list[str | None]
    """Per character, pinyin with the tone as a digit (5 is the light tone); None when unread."""
    in_phrase: list[bool]
    """Per character, whether pypinyin knows the word it sits in."""
    words: list[tuple[int, int]]
    """The words pypinyin reads as one, as (start, end)."""


def _syllables(run: str) -> list[str]:
    return lazy_pinyin(
        run,
        style=Style.TONE3,
        neutral_tone_with_five=True,
        errors=lambda unknown: list(unknown),
    )


def _words(run: str) -> Iterator[str]:
    yield from _segmenter.seg(run)


def look_up(text: str) -> LineLookup:
    syllables: list[str | None] = [None] * len(text)
    in_phrase = [False] * len(text)
    words: list[tuple[int, int]] = []
    for run in _HAN_RUN.finditer(text):
        read = _syllables(run[0])
        if len(read) != len(run[0]):
            read = [_syllables(char)[0] for char in run[0]]
        for index, (char, syllable) in enumerate(zip(run[0], read, strict=True), run.start()):
            syllables[index] = None if syllable == char else syllable
        at = run.start()
        for word in _words(run[0]):
            end = at + len(word)
            words.append((at, end))
            if len(word) >= 2 and word in PHRASES_DICT:
                in_phrase[at:end] = [True] * len(word)
            at = end
    return LineLookup(syllables, in_phrase, words)
