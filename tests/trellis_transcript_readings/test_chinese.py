"""Chinese readings of neutral sentences: particles, light tones and the script."""

import pytest

from tests.trellis_transcript_readings.support import read
from trellis_transcript_readings.chinese.engine import SimplifiedChineseEngine
from trellis_transcript_readings.engine import UnsupportedScriptError
from trellis_transcript_readings.model import Mandarin


@pytest.fixture(scope="module")
def engine() -> SimplifiedChineseEngine:
    return SimplifiedChineseEngine()


def pinyin(engine: SimplifiedChineseEngine, text: str) -> list[str]:
    (line,) = engine.read([text])
    return [piece.reading.pinyin for piece in line.pieces if isinstance(piece.reading, Mandarin)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("他喜欢现在的当下", ["de", "dāng"]),
        ("姐姐想当画家", ["dāng", "huà"]),
        ("她拿了第一名", ["dì", "yī", "míng"]),
        ("老师教大家画画", ["jiāo", "dà", "jiā"]),
        ("他认真地听", ["zhēn", "de"]),
        ("我不了解", ["bù", "liǎo", "jiě"]),
    ],
)
def test_words_around_settle_the_reading(
    engine: SimplifiedChineseEngine, text: str, expected: list[str]
) -> None:
    syllables = pinyin(engine, text)

    assert any(syllables[at : at + len(expected)] == expected for at in range(len(syllables))), (
        syllables
    )


def test_hai_before_a_pronoun_is_marked(engine: SimplifiedChineseEngine) -> None:
    pieces = [piece for piece in read(engine, "他还没还我钱") if piece.startswith("还")]

    assert pieces == ["还(hái)", "还(hái)?"]


def test_one_piece_for_each_character_in_both_notations(engine: SimplifiedChineseEngine) -> None:
    (line,) = engine.read(["我们的朋友"])

    assert [piece.text for piece in line.pieces] == ["我", "们", "的", "朋", "友"]
    assert line.pieces[2].reading == Mandarin("de", "˙ㄉㄜ")
    assert line.pieces[4].reading == Mandarin("you", "˙ㄧㄡ")


def test_traditional_text_is_refused(engine: SimplifiedChineseEngine) -> None:
    with pytest.raises(UnsupportedScriptError):
        engine.read(["我們的學校很漂亮", "請開門"])


def test_one_traditional_name_does_not_refuse_a_transcript(
    engine: SimplifiedChineseEngine,
) -> None:
    lines = engine.read(["这个书店叫學友", "我们经过这里时会进去看书"])

    assert len(lines) == 2


def test_other_characters_have_no_reading(engine: SimplifiedChineseEngine) -> None:
    assert read(engine, "OK，好 😀")[0] == "OK，"
