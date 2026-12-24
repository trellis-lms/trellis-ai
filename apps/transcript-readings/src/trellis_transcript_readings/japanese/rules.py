"""Readings the dictionary gets wrong and the words around can settle.

Each rule changes the words of one line in place and records how sure it is.
"""

import re
from typing import Final

from trellis_transcript_readings.japanese import words as lists
from trellis_transcript_readings.japanese.word import Verdict, Word

# A dictionary preference for a formal reading a learner would not expect.
_PREFERRED: Final = {("私", "ワタクシ"): "ワタシ"}

_HOU: Final = "ホウ"
_KATA: Final = "カタ"
# Captions may break a phrase with a space, half or full width, right after 方.
_GAP: Final = r"[ \u3000]?"
# What follows 方 when two things are compared (の方がいい).
_COMPARED: Final = re.compile(
    _GAP
    + r"(が|は|も)? ?(いい|よい|良い|よかっ|良かっ|多い|少ない|高い|低い|強い|弱い|早い|速い|安い"
    r"|好き|楽|上手|便利|ずっと)"
)
_TOWARDS: Final = re.compile(_GAP + r"(へ|に向|を向|に寄|に行|に近|まで)")
# What follows 方 when it is the subject or the end of a phrase, so a person is meant.
_PERSON_PHRASE_END: Final = re.compile(r"(が|は|も|です|でし|だ|から|って|か|、|。| |\u3000|$)")
_POINTING: Final = frozenset({"この", "その", "あの", "どの"})
_ONGOING: Final = frozenset({"いる", "てる", "でる", "おる", "られる", "れる", "らっしゃる"})
_KIND_PERSON: Final = frozenset({"若い", "偉い", "優しい"})
_HONORIFIC: Final = frozenset({"お", "ご"})

# 今日 before these is often こんにち, "these days".
_FORMAL_TODAY: Final = re.compile("では|におけ|におい")

# 行っ is いっ (went) or おこなっ (carried out).
_WENT: Final = "イッ"
_DESTINATION_PARTICLES: Final = frozenset({"へ", "まで"})
_PLACE_ENDINGS: Final = tuple("屋館店園場院校駅所社寺港")
_GOING_ON: Final = re.compile(r"て(き|く|み|らっしゃ|まいり|ま[すし]た?$)")


def _is_person(noun: Word) -> bool:
    return (
        noun.surface in lists.PERSON
        or noun.surface.endswith(lists.PERSON_SUFFIXES)
        or noun.is_person_name
    )


def _after_pointing(compared: bool, towards: bool, phrase_end: bool) -> tuple[str, Verdict]:
    if compared:
        return _HOU, Verdict.SETTLED
    if towards or not phrase_end:
        return _HOU, Verdict.DOUBTFUL
    return _KATA, Verdict.DOUBTFUL


def _after_no(
    words: list[Word], at: int, leaning: bool, phrase_end: bool
) -> tuple[str, Verdict] | None:
    """XのX方: a person (かた) or a side (ほう), by what X is. ``leaning``: compared or towards."""
    owner = words[at - 2]
    if _is_person(owner):
        if leaning:
            return _HOU, Verdict.DOUBTFUL
        return _KATA, Verdict.SETTLED if phrase_end else Verdict.DOUBTFUL
    if owner.surface in lists.GROUP:
        if leaning:
            return _HOU, Verdict.DOUBTFUL
        return (_KATA if phrase_end else _HOU), Verdict.DOUBTFUL
    # お持ちの方
    if owner.word_class == "動詞" and at >= 4 and words[at - 3].surface in _HONORIFIC:
        return _KATA, Verdict.SETTLED
    return None


def _after_predicate(word: Word, previous: Word, compared: bool) -> tuple[str, Verdict]:
    ongoing = previous.surface in _ONGOING
    if compared:
        return (_KATA, Verdict.DOUBTFUL) if ongoing else (_HOU, Verdict.SETTLED)
    if ongoing:
        return _KATA, Verdict.SETTLED
    if previous.surface in _KIND_PERSON:
        return _KATA, Verdict.DOUBTFUL
    return word.reading or _HOU, Verdict.DOUBTFUL


def _read_kata(text: str, words: list[Word], at: int) -> tuple[str, Verdict] | None:
    """The reading of a lone 方, or None to leave it to the doubt check."""
    if at == 0:
        return None
    word, previous = words[at], words[at - 1]
    after = text[word.end :]
    compared = bool(_COMPARED.match(after)) or "より" in text[max(0, word.start - 12) : word.start]
    towards = bool(_TOWARDS.match(after))
    phrase_end = bool(_PERSON_PHRASE_END.match(after))
    if previous.surface in _POINTING:
        return _after_pointing(compared, towards, phrase_end)
    if previous.surface == "の" and at >= 2:
        return _after_no(words, at, compared or towards, phrase_end)
    if previous.word_class in ("動詞", "助動詞", "形容詞"):
        return _after_predicate(word, previous, compared)
    return None


def _went(text: str, words: list[Word], at: int) -> bool:
    """Whether the words around show that 行っ is going somewhere."""
    if _GOING_ON.match(text[words[at].end :]):
        return True
    if at == 0:
        return False
    previous = words[at - 1]
    if previous.surface in _DESTINATION_PARTICLES:
        return True
    if previous.surface != "に" or at < 2:
        return False
    goal = words[at - 2]
    # 買いに行っ, 学校に行っ, どこに行っ
    return (
        goal.word_class in ("動詞", "代名詞")
        or goal.pos[2] == "地名"
        or goal.surface.endswith(_PLACE_ENDINGS)
    )


def apply(text: str, words: list[Word]) -> None:
    for at, word in enumerate(words):
        if word.reading is None:
            continue
        word.reading = _PREFERRED.get((word.surface, word.reading), word.reading)
        if word.surface == "方" and word.reading in (_HOU, _KATA):
            found = _read_kata(text, words, at)
            if found is not None:
                word.reading, word.verdict = found
        elif word.surface == "行っ":
            if _went(text, words, at):
                word.reading, word.verdict = _WENT, Verdict.SETTLED
            else:
                word.verdict = Verdict.DOUBTFUL
        elif word.surface == "今日" and _FORMAL_TODAY.match(text, word.end):
            word.verdict = Verdict.DOUBTFUL
        if "日本" in word.surface:
            official = any(
                text.startswith(name, word.start) or name in word.surface
                for name in lists.NIPPON_NAMES
            )
            if not official:
                word.reading = word.reading.replace("ニッポン", "ニホン")
            word.verdict = Verdict.SETTLED
        if re.search("[言云]う", word.surface) and "ユウ" in word.reading:
            word.reading = word.reading.replace("ユウ", "イウ")
            word.verdict = Verdict.SETTLED
