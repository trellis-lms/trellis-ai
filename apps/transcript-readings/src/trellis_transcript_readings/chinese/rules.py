"""Readings pypinyin gets wrong and the words around can settle: particles and light tones.

The tones of 一 and 不 are the dictionary ones, not the tones they change to in speech.
"""

import re
from typing import Final

from trellis_transcript_readings.chinese import words as lists
from trellis_transcript_readings.chinese.lookup import HAN, LineLookup

LIGHT_TONE: Final = "5"
_TONES: Final = "12345"
# 的当下, 的当地: 的 is the particle and 当 is dāng.
_PRESENT_AFTER_DE: Final = re.compile("当[下时地天今前年代中初场]")
# 很…地, 非常…地: what stands between is an adverbial.
_DEGREE: Final = re.compile("(很|非常|特别|十分|极)[㐀-鿿]{1,2}$")
# 还 before a pronoun may be huán, "to give back" (还我钱), as much as hái.
_RETURNED_TO: Final = ("我", "你", "您", "他", "她", "它", "咱")
# Phrases beginning with a pronoun before which 还 can only be hái.
_STILL_BEFORE: Final = ("我行我素",)


def _cuts_a_word(words: list[tuple[int, int]], start: int, end: int) -> bool:
    """True when [start, end) takes part of a longer word."""
    return any(
        low < end
        and high > start
        and not (start <= low and high <= end)
        and not (low <= start and end <= high)
        for low, high in words
    )


def _light_applies(word: str, text: str, start: int, end: int) -> bool:
    before, after = text[:start], text[end:]
    if word == "东西":
        # 东西 beside 南 or 北 are directions.
        return not re.search("[南北]", text[max(0, start - 1) : end + 1])
    if word == "多少":
        return not before.endswith("或")
    if word == "地方":
        return not re.match("政府|财政", after)
    return True


def _light_tones(text: str, found: LineLookup) -> dict[int, str]:
    out: dict[int, str] = {}
    for word in lists.LIGHT:
        for match in re.finditer(word, text):
            start, end = match.span()
            syllable = found.syllables[start + 1]
            if syllable is None or _cuts_a_word(found.words, start, end):
                continue
            if _light_applies(word, text, start, end):
                out[start + 1] = syllable.rstrip(_TONES) + LIGHT_TONE
    return out


def _within(text: str, at: int, words: tuple[str, ...]) -> bool:
    return any(
        match.start() <= at < match.end() for word in words for match in re.finditer(word, text)
    )


def _le(text: str, at: int) -> str | None:
    before = text[:at]
    if _within(text, at, lists.LIAO) or before.endswith("不"):
        return "liao3"
    # 吃得了 and 取得了 differ: after 得 only the verbs listed leave no doubt.
    if before.endswith("得") and not before.endswith(lists.VERBS_WITH_DE):
        return None
    return "le5"


def _is_adverbial_de(text: str, at: int) -> bool:
    if at == 0 or any(text.startswith(noun, at) for noun in lists.DI_NOUNS):
        return False
    before = text[:at]
    doubled = at >= 2 and before[-1] == before[-2] and HAN.match(before[-1]) is not None
    return doubled or bool(_DEGREE.search(before)) or before.endswith(lists.ADVERBIALS)


def _particle(text: str, at: int) -> dict[int, str]:
    """What the words around settle for the character at ``at``, and for its neighbour."""
    before, after = text[:at], text[at + 1 :]
    match text[at]:
        case "一":
            return {at: "yi1"}
        case "的" if _PRESENT_AFTER_DE.match(after):
            return {at: "de5", at + 1: "dang1"}
        case "当" if after.startswith(("下", *lists.OCCUPATIONS)):
            return {at: "dang1"}
        case "了":
            syllable = _le(text, at)
            return {} if syllable is None else {at: syllable}
        case "地" if _is_adverbial_de(text, at):
            return {at: "de5"}
        case "教" if after.startswith(lists.TAUGHT) and not (
            before and before[-1] in lists.RELIGION_BEFORE
        ):
            return {at: "jiao1"}
    return {}


def doubtful(text: str) -> frozenset[int]:
    """Positions where the words around leave two readings open, so neither is sure."""
    return frozenset(
        at
        for at, char in enumerate(text)
        if char == "还"
        and text.startswith(_RETURNED_TO, at + 1)
        and not text.startswith(_STILL_BEFORE, at + 1)
    )


def settled(text: str, found: LineLookup) -> dict[int, str]:
    """Per position, the syllables these rules are sure of."""
    out = _light_tones(text, found)
    for at, char in enumerate(text):
        if char == "不" and (found.syllables[at] or "").startswith("bu"):
            out[at] = "bu4"
        else:
            out.update(_particle(text, at))
    return out
