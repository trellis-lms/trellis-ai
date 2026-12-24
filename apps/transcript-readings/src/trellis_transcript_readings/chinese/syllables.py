"""One syllable written both ways: pinyin with its tone mark, and zhuyin."""

import re
from typing import Final

from pypinyin import Style
from pypinyin.contrib.tone_convert import to_tone
from pypinyin.style import convert

from trellis_transcript_readings.model import Mandarin

_LIGHT_MARK: Final = "˙"
_ZHUYIN: Final = re.compile("[˙ㄅ-ㄩ]+[ˊˇˋ]?")


def write(syllable: str) -> Mandarin | None:
    """``syllable`` has its tone as a digit; None when it has no zhuyin."""
    pinyin = to_tone(syllable)
    zhuyin = str(convert(pinyin, Style.BOPOMOFO, strict=False, default=None) or "")
    # pypinyin puts the dot of the light tone after the syllable; it is written before it.
    if zhuyin.endswith(_LIGHT_MARK):
        zhuyin = _LIGHT_MARK + zhuyin.removesuffix(_LIGHT_MARK)
    return Mandarin(pinyin, zhuyin) if _ZHUYIN.fullmatch(zhuyin) else None
