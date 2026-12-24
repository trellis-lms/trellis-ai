"""Which readings to mark as possibly wrong, for words no rule has decided."""

import unicodedata
from typing import Final

from trellis_transcript_readings.japanese import words as lists
from trellis_transcript_readings.japanese.tokenizer import Tokenizer
from trellis_transcript_readings.japanese.word import Verdict, Word

# The combining marks that voice a kana: 箱 はこ and ばこ are one reading.
_VOICING: Final = dict.fromkeys((0x3099, 0x309A))


def _unrelated(readings: frozenset[str]) -> bool:
    """Whether two of the readings have no sound in common, as うわぎ and じょうい."""
    sounds = [
        set(unicodedata.normalize("NFD", reading).translate(_VOICING)) for reading in readings
    ]
    return any(not one & other for at, one in enumerate(sounds) for other in sounds[at + 1 :])


def _well_known(surface: str) -> bool:
    return surface in lists.WELL_KNOWN or any(
        surface.endswith(suffix) and surface.removesuffix(suffix) in lists.WELL_KNOWN
        for suffix in lists.WELL_KNOWN_SUFFIXES
    )


def _follows_name(word: Word, previous: Word | None) -> bool:
    """A lone kanji written onto a name often takes another reading (川 after a river's name)."""
    return (
        previous is not None
        and previous.end == word.start
        and previous.word_class == "名詞"
        and previous.is_proper_noun
    )


def is_doubtful(word: Word, previous: Word | None, tokenizer: Tokenizer) -> bool:
    if word.verdict is not None:
        return word.verdict is Verdict.DOUBTFUL
    # The names of people and places are the commonest misreadings.
    if word.is_proper_noun and (word.is_person_name or not _well_known(word.surface)):
        return True
    if word.surface in lists.TWO_WAY:
        return True
    readings = tokenizer.readings_of(word.surface, word.word_class)
    if len(word.surface) > 1:
        # Most longer words with two readings differ only slightly; marking them all marks a fifth
        # of a line, so only a noun that could be two different words is marked.
        return (
            word.word_class == "名詞"
            and word.surface not in lists.SETTLED_WORDS
            and _unrelated(readings)
        )
    if len(readings) <= 1:
        return False
    return (word.surface, word.reading) not in lists.SETTLED_KANJI or _follows_name(word, previous)
