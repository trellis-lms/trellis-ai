"""Splits a word's reading so that it covers only the kanji: 食べる is 食(た) + べる."""

from dataclasses import dataclass

from trellis_transcript_readings.japanese.kana import is_kana, to_hiragana


@dataclass(frozen=True, slots=True)
class Ruby:
    """``surface[start:end]`` is read ``reading``."""

    start: int
    end: int
    reading: str


def _groups(surface: str) -> list[tuple[int, int, bool]]:
    """Runs of the surface as (start, end, is kana)."""
    groups: list[tuple[int, int, bool]] = []
    for index, char in enumerate(surface):
        # ヶ is in the katakana block but stands for a kanji (一ヶ月).
        kana = is_kana(char) and char != "ヶ"
        if groups and groups[-1][2] == kana:
            groups[-1] = (groups[-1][0], index + 1, kana)
        else:
            groups.append((index, index + 1, kana))
    return groups


def _matches(
    surface: str, groups: list[tuple[int, int, bool]], reading: str, limit: int = 2
) -> list[list[Ruby]]:
    """Up to ``limit`` ways to share ``reading`` over the groups; two are enough to be ambiguous."""
    if not groups:
        return [] if reading else [[]]
    (start, end, kana), rest = groups[0], groups[1:]
    found: list[list[Ruby]] = []
    if kana:
        spelled = to_hiragana(surface[start:end])
        if reading.startswith(spelled):
            found = _matches(surface, rest, reading[len(spelled) :])
        return found
    for size in range(1, len(reading) + 1):
        for tail in _matches(surface, rest, reading[size:]):
            found.append([Ruby(start, end, reading[:size]), *tail])
            if len(found) >= limit:
                return found
    return found


def split(surface: str, reading: str) -> list[Ruby]:
    """``reading`` in hiragana. An ambiguous or impossible split keeps the word whole."""
    matches = _matches(surface, _groups(surface), reading)
    if len(matches) == 1:
        return matches[0]
    return [Ruby(0, len(surface), reading)]
