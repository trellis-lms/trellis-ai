"""SudachiPy behind the two questions the engine asks: the words of a text, a word's readings."""

import re
from collections.abc import Iterable
from functools import lru_cache
from itertools import pairwise
from typing import Final, Protocol

from sudachipy import Dictionary, SplitMode

from trellis_transcript_readings.japanese.kana import is_kana
from trellis_transcript_readings.japanese.word import Word

# Punctuation and spaces are never read.
_SILENT_CLASSES: Final = frozenset({"補助記号", "空白"})
# Half-width and full-width digits.
_HAS_DIGIT: Final = re.compile(r"[0-9\uff10-\uff19]")
# After a kanji, colloquial めっちゃ is otherwise taken for a verb ending (服 + めっちゃ becomes 服め +
# っちゃ), so the line is cut before it.
_CUT: Final = re.compile(r"(?<=[㐀-鿿々])(?=めっちゃ|めっさ|めちゃくちゃ)")


class _Morpheme(Protocol):
    """What is used of SudachiPy's morphemes and dictionary; the package ships no type stubs."""

    def surface(self) -> str: ...
    def reading_form(self) -> str: ...
    def part_of_speech(self) -> tuple[str, ...]: ...
    def begin(self) -> int: ...
    def end(self) -> int: ...
    def is_oov(self) -> bool: ...


class _Splitter(Protocol):
    def tokenize(self, text: str) -> Iterable[_Morpheme]: ...


class _Dictionary(Protocol):
    def lookup(self, surface: str) -> Iterable[_Morpheme]: ...


class Tokenizer:
    def __init__(self) -> None:
        dictionary = Dictionary(dict="core")
        self._dictionary: _Dictionary = dictionary
        self._tokenizer: _Splitter = dictionary.tokenizer(mode=SplitMode.C)

    def words(self, text: str) -> list[Word]:
        cuts = [0, *(match.start() for match in _CUT.finditer(text)), len(text)]
        words: list[Word] = []
        for low, high in pairwise(cuts):
            for found in self._tokenizer.tokenize(text[low:high]):
                surface = found.surface()
                pos = tuple(found.part_of_speech())
                reading: str | None = found.reading_form()
                if pos[0] in _SILENT_CLASSES:
                    reading = None
                elif found.is_oov():
                    # Numerals are flagged unknown too; a real kana reading of them is kept, except
                    # for digit strings, which are spelled digit by digit.
                    if is_kana(surface):
                        reading = surface
                    elif reading == surface or _HAS_DIGIT.search(surface):
                        reading = None
                if reading is not None and not is_kana(reading):
                    reading = None
                words.append(Word(low + found.begin(), low + found.end(), surface, reading, pos))
        return words

    @lru_cache(maxsize=20_000)  # noqa: B019 - one tokenizer lives as long as the worker
    def readings_of(self, surface: str, word_class: str) -> frozenset[str]:
        """The readings the dictionary lists for exactly this spelling as this class of word,
        proper nouns aside."""
        return frozenset(
            entry.reading_form()
            for entry in self._dictionary.lookup(surface)
            if entry.surface() == surface
            and entry.part_of_speech()[0] == word_class
            and entry.part_of_speech()[1] != "固有名詞"
        )
