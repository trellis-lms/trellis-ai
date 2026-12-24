"""Turns the readings found in a caption line into its pieces.

Engines only say which stretches of the text have a reading. Everything between them is copied from
the text, so the pieces of a line joined together are the line, whatever an engine does.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from trellis_transcript_readings.constants import MAX_READING_CHARS
from trellis_transcript_readings.model import Kana, Line, Mandarin, Piece, Reading


@dataclass(frozen=True, slots=True)
class Span:
    """``text[start:end]`` is read ``reading``."""

    start: int
    end: int
    reading: Reading
    uncertain: bool = False


def _fits(reading: Reading) -> bool:
    values: tuple[str, ...]
    match reading:
        case Kana(kana):
            values = (kana,)
        case Mandarin(pinyin, zhuyin):
            values = (pinyin, zhuyin)
    return all(0 < len(value) <= MAX_READING_CHARS and not value.isspace() for value in values)


def build_line(text: str, spans: Iterable[Span]) -> Line:
    """``spans`` in any order; one that overlaps an earlier one or leaves the text is dropped."""
    pieces: list[Piece] = []
    done = 0
    for span in sorted(spans, key=lambda item: item.start):
        if span.start < done or span.end <= span.start or span.end > len(text):
            continue
        if not _fits(span.reading):
            continue
        if span.start > done:
            pieces.append(Piece(text[done : span.start]))
        pieces.append(Piece(text[span.start : span.end], span.reading, span.uncertain))
        done = span.end
    if done < len(text):
        pieces.append(Piece(text[done:]))
    return Line(tuple(pieces))
