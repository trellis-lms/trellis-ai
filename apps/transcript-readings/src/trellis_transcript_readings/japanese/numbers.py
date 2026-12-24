"""Numbers read together with their counter, as one piece: 5分 is ごふん, 3本 is さんぼん.

The dictionary reads digits one at a time and does not apply the sound changes between a number and
its counter, so these readings are built here. A number before anything that is not a counter listed
below (mg, kg, a product name) gets no reading.
"""

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
from typing import Final

_ONES: Final = ("", "いち", "に", "さん", "よん", "ご", "ろく", "なな", "はち", "きゅう")
_KANJI_DIGITS: Final = {char: value for value, char in enumerate("一二三四五六七八九", 1)}
_KANJI_UNITS: Final = {"十": 10, "百": 100, "千": 1000}
_MYRIAD: Final = 10**4
_OKU: Final = 10**8
_MAX_DIGITS: Final = 12

_THOUSANDS: Final = {1: "せん", 3: "さんぜん", 8: "はっせん"}
_HUNDREDS: Final = {1: "ひゃく", 3: "さんびゃく", 6: "ろっぴゃく", 8: "はっぴゃく"}


class Sound(Enum):
    """How the first sound of a counter meets the number before it."""

    PLAIN = "plain"
    K = "k"
    H = "h"
    S = "s"
    T = "t"


# The last part of a number (1, 6, 8, 10 or 100) that doubles the consonant of the counter.
_DOUBLING: Final = {
    Sound.K: (1, 6, 8, 10, 100),
    Sound.H: (1, 6, 8, 10, 100),
    Sound.S: (1, 8, 10),
    Sound.T: (1, 8, 10),
}
_P_SOUND: Final = {"は": "ぱ", "ひ": "ぴ", "ふ": "ぷ", "へ": "ぺ", "ほ": "ぽ"}
_B_SOUND: Final = {"は": "ば", "ひ": "び", "へ": "べ", "ほ": "ぼ"}

_COUNTERS: Final[dict[str, tuple[str, Sound]]] = {
    "週間": ("しゅうかん", Sound.S),
    "時間": ("じかん", Sound.PLAIN),
    "年間": ("ねんかん", Sound.PLAIN),
    "ヶ月": ("かげつ", Sound.K),
    "か月": ("かげつ", Sound.K),
    "カ月": ("かげつ", Sound.K),
    "箇月": ("かげつ", Sound.K),
    "ヵ月": ("かげつ", Sound.K),
    "回": ("かい", Sound.K),
    "分": ("ふん", Sound.H),
    "人": ("にん", Sound.PLAIN),
    "つ": ("つ", Sound.PLAIN),
    "年": ("ねん", Sound.PLAIN),
    "歳": ("さい", Sound.S),
    "才": ("さい", Sound.S),
    "月": ("がつ", Sound.PLAIN),
    "日": ("にち", Sound.PLAIN),
    "時": ("じ", Sound.PLAIN),
    "円": ("えん", Sound.PLAIN),
    "個": ("こ", Sound.K),
    "本": ("ほん", Sound.H),
    "匹": ("ひき", Sound.H),
    "杯": ("はい", Sound.H),
    "枚": ("まい", Sound.PLAIN),
    "台": ("だい", Sound.PLAIN),
    "階": ("かい", Sound.K),
    "度": ("ど", Sound.PLAIN),
    "秒": ("びょう", Sound.PLAIN),
    "冊": ("さつ", Sound.S),
    "件": ("けん", Sound.K),
    "点": ("てん", Sound.T),
    "倍": ("ばい", Sound.PLAIN),
    "番": ("ばん", Sound.PLAIN),
    "代": ("だい", Sound.PLAIN),
    "割": ("わり", Sound.PLAIN),
    "晩": ("ばん", Sound.PLAIN),
    "泊": ("はく", Sound.H),
    "発": ("はつ", Sound.H),
    "軒": ("けん", Sound.K),
    "歩": ("ほ", Sound.H),
    "章": ("しょう", Sound.S),
    "位": ("い", Sound.PLAIN),
    "名": ("めい", Sound.PLAIN),
    "社": ("しゃ", Sound.S),
    "戦": ("せん", Sound.S),
    "勝": ("しょう", Sound.S),
}

# Counters whose readings are their own words.
_THINGS: Final = {
    1: "ひと",
    2: "ふた",
    3: "みっ",
    4: "よっ",
    5: "いつ",
    6: "むっ",
    7: "なな",
    8: "やっ",
    9: "ここの",
}
_FEW_PEOPLE: Final = {1: "ひとり", 2: "ふたり"}
_FEW_NIGHTS: Final = {1: "ひとばん", 2: "ふたばん"}
_DAYS: Final = {
    2: "ふつか",
    3: "みっか",
    4: "よっか",
    5: "いつか",
    6: "むいか",
    7: "なのか",
    8: "ようか",
    9: "ここのか",
    10: "とおか",
    14: "じゅうよっか",
    20: "はつか",
    24: "にじゅうよっか",
}
_AGE_OF_MAJORITY: Final = 20

# \uff10-\uff19 are the full-width digits, \uff0c and \uff0e the full-width comma and point.
_DIGIT: Final = r"[0-9\uff10-\uff19]"
_NUMBER: Final = rf"{_DIGIT}+(?:[,\uff0c]{_DIGIT}{{3}})*[万億]?|[一二三四五六七八九十百千万億]+"
_COUNTER_CHOICE: Final = "|".join(sorted(_COUNTERS, key=len, reverse=True))
COUNTED: Final = re.compile(
    r"(?<![0-9\uff10-\uff19.\uff0e,\uff0c])"
    rf"(?P<number>{_NUMBER}) ?(?P<counter>{_COUNTER_CHOICE})(?P<whole>(?<=[晩日年])中)?"
)
_FRACTION_FOLLOWS: Final = re.compile(r"の[0-9\uff10-\uff19一二三四五六七八九十]")


@dataclass(frozen=True, slots=True)
class Counted:
    reading: str
    sure: bool


def _kanji_value(text: str) -> int:
    total = section = digit = 0
    for char in text:
        if char in _KANJI_DIGITS:
            digit = _KANJI_DIGITS[char]
        elif char in _KANJI_UNITS:
            section += (digit or 1) * _KANJI_UNITS[char]
            digit = 0
        else:
            unit = _MYRIAD if char == "万" else _OKU
            total += (section + digit or 1) * unit
            section = digit = 0
    return total + section + digit


def number_value(text: str) -> int | None:
    """The value of a number written in digits, kanji or both (3万); None when it is not one."""
    text = unicodedata.normalize("NFKC", text).replace(",", "")
    if text.isdecimal():
        # A leading zero is a code or a time, not a quantity.
        if len(text) > _MAX_DIGITS or (len(text) > 1 and text.startswith("0")):
            return None
        return int(text)
    if text[0].isdecimal():
        digits, unit = text[:-1], _MYRIAD if text.endswith("万") else _OKU
        return int(digits) * unit if len(digits) <= _MAX_DIGITS else None
    return _kanji_value(text)


def _spoken(value: int) -> list[tuple[int, str]]:
    """The reading of ``value`` as (value of the part, kana) from the largest part down."""
    parts: list[tuple[int, str]] = []
    for unit, name in ((_OKU, "おく"), (_MYRIAD, "まん")):
        if value >= unit:
            parts += [*_spoken(value // unit), (unit, name)]
            value %= unit
    thousands, value = divmod(value, 1000)
    if thousands:
        parts.append((1000, _THOUSANDS.get(thousands, _ONES[thousands] + "せん")))
    hundreds, value = divmod(value, 100)
    if hundreds:
        parts.append((100, _HUNDREDS.get(hundreds, _ONES[hundreds] + "ひゃく")))
    tens, value = divmod(value, 10)
    if tens:
        parts.append((10, ("" if tens == 1 else _ONES[tens]) + "じゅう"))
    if value:
        parts.append((value, _ONES[value]))
    return parts


def _irregular(value: int, counter: str, before: str) -> Counted | None:
    if counter == "人" and value in _FEW_PEOPLE:
        return Counted(_FEW_PEOPLE[value], sure=True)
    if counter == "晩" and value in _FEW_NIGHTS:
        return Counted(_FEW_NIGHTS[value], sure=True)
    if counter in ("歳", "才") and value == _AGE_OF_MAJORITY:
        # はたち is usual, にじゅっさい is not wrong.
        return Counted("はたち", sure=False)
    if counter == "日":
        if value == 1:
            first_of_month = before.endswith("月")
            return Counted("ついたち" if first_of_month else "いちにち", sure=first_of_month)
        if value in _DAYS:
            return Counted(_DAYS[value], sure=True)
    return None


def _number_before(last: int, tail: str, counter: str) -> str:
    """The last part of the number as it is said before this counter."""
    if last == 4 and counter in ("年", "人", "円", "時", "時間", "年間", "日"):
        return "よ"
    if last == 4 and counter == "月":
        return "し"
    if last == 7 and counter in ("月", "時", "時間", "日"):
        return "しち"
    if last == 9 and counter in ("月", "時", "時間", "日"):
        return "く"
    return tail


def _join(last: int, tail: str, counter: str, reading: str, sound: Sound) -> str:
    """Applies the sound changes where the number meets the counter."""
    if last in _DOUBLING.get(sound, ()):
        doubled = {1: "いっ", 6: "ろっ", 8: "はっ", 10: tail[:-3] + "じゅっ", 100: tail[:-1] + "っ"}
        if sound is Sound.H:
            reading = _P_SOUND[reading[0]] + reading[1:]
        return doubled[last] + reading
    if sound is Sound.H and last in (3, 1000, _MYRIAD):
        voiced = _B_SOUND if counter in ("本", "匹", "杯") else _P_SOUND
        return tail + voiced[reading[0]] + reading[1:]
    if sound is Sound.H and last == 4 and counter in ("分", "泊"):
        return tail + _P_SOUND[reading[0]] + reading[1:]
    if last == 3 and counter in ("階", "軒"):
        return tail + {"階": "がい", "軒": "げん"}[counter]
    return tail + reading


def read_counted(value: int, counter: str, before: str, after: str) -> Counted | None:
    """``before`` and ``after`` are the rest of the line around the number and its counter."""
    if value <= 0:
        return None
    if counter == "つ":
        return Counted(_THINGS[value] + "つ", sure=True) if value in _THINGS else None
    irregular = _irregular(value, counter, before)
    if irregular is not None:
        return irregular
    reading, sound = _COUNTERS[counter]
    if counter == "分" and _FRACTION_FOLLOWS.match(after):
        reading, sound = "ぶん", Sound.PLAIN
    parts = _spoken(value)
    last, tail = parts[-1]
    head = "".join(kana for _, kana in parts[:-1])
    tail = _number_before(last, tail, counter)
    # Months above twelve are not months, and nights are counted in two ways.
    sure = not (counter == "月" and value > 12) and counter != "晩"
    return Counted(head + _join(last, tail, counter, reading, sound), sure)
