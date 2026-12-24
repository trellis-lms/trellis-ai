"""A word of a Japanese line as the rules see it."""

from dataclasses import dataclass
from enum import Enum


class Verdict(Enum):
    """What a rule decided about a word's reading; unset leaves it to the doubt check."""

    SETTLED = "settled"
    DOUBTFUL = "doubtful"


@dataclass(slots=True)
class Word:
    start: int
    end: int
    surface: str
    reading: str | None
    """Katakana, as the dictionary writes it; None when the word has no reading."""
    pos: tuple[str, ...]
    """SudachiDict part of speech: class, subclass, detail, ..."""
    verdict: Verdict | None = None

    @property
    def word_class(self) -> str:
        return self.pos[0]

    @property
    def is_proper_noun(self) -> bool:
        return self.pos[1] == "固有名詞"

    @property
    def is_person_name(self) -> bool:
        return self.pos[2] == "人名"
