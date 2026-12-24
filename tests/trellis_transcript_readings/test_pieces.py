"""Joined pieces are the caption text exactly, whatever the text holds."""

import random

import pytest

from tests.trellis_transcript_readings.support import joined
from trellis_transcript_readings.chinese.engine import SimplifiedChineseEngine
from trellis_transcript_readings.engine import ReadingEngine
from trellis_transcript_readings.japanese.engine import JapaneseEngine
from trellis_transcript_readings.model import Kana
from trellis_transcript_readings.pieces import Span, build_line

_FRAGMENTS = (
    *"今日行方一人分食言々〆ヶ学这们的了地不",
    *"かなカナabcＡＢ012０１２万",
    *"，。、！？.,()「」〜ー・…",
    " ",
    "  ",
    "\u3000",
    "\n",
    "\r\n",
    "\t",
    "\u200b",
    "\u00a0",
    "😀",
    "👨\u200d👩\u200d👧",
    "🇯🇵",
    "e\u0301",
    "か\u3099",
    "\U00020bb7",
    "㍿",
    "ｶﾞ",
    "〇",
    "めっちゃ",
    "1,200円",
    "20歳",
)


def _odd_texts(count: int) -> list[str]:
    chooser = random.Random(7)  # noqa: S311 - repeatable test input
    texts = ["".join(chooser.choices(_FRAGMENTS, k=chooser.randint(1, 30))) for _ in range(count)]
    return [*texts, " ", "\n\n", "  edge  ", "a" * 1000]


@pytest.mark.parametrize("engine", [JapaneseEngine(), SimplifiedChineseEngine()])
def test_pieces_join_to_the_text(engine: ReadingEngine) -> None:
    texts = _odd_texts(600)

    for text, line in zip(texts, engine.read(texts), strict=True):
        assert joined(line) == text
        assert all(piece.text for piece in line.pieces)
        assert all(piece.reading is not None for piece in line.pieces if piece.uncertain)


def test_a_bad_span_cannot_change_the_text() -> None:
    reading = Kana("あ")
    spans = [
        Span(2, 4, reading),
        Span(3, 5, reading),
        Span(5, 5, reading),
        Span(6, 99, reading),
        Span(0, 1, Kana("あ" * 201)),
    ]

    line = build_line("abcdefgh", spans)

    assert [piece.text for piece in line.pieces] == ["ab", "cd", "efgh"]
