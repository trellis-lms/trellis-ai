"""Character classes and conversions of Japanese text."""

import re
from typing import Final

# Kanji and the marks that stand for one (々, 〆, the ヶ of 一ヶ月).
KANJI: Final = re.compile(r"[㐀-鿿豈-﫿々〆ヶ\U00020000-\U0003134f]")

_KATAKANA_TO_HIRAGANA: Final = str.maketrans(
    {chr(code): chr(code - 0x60) for code in range(ord("ァ"), ord("ヶ") + 1)}
)


def has_kanji(text: str) -> bool:
    return KANJI.search(text) is not None


def is_kana(text: str) -> bool:
    return bool(text) and all("ぁ" <= char <= "ヿ" for char in text)


def to_hiragana(text: str) -> str:
    return text.translate(_KATAKANA_TO_HIRAGANA)
