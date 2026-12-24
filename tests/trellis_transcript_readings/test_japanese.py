"""Japanese readings of neutral sentences: the cases the dictionary alone gets wrong."""

import pytest

from tests.trellis_transcript_readings.support import read
from trellis_transcript_readings.japanese.engine import JapaneseEngine
from trellis_transcript_readings.japanese.okurigana import split


@pytest.fixture(scope="module")
def engine() -> JapaneseEngine:
    return JapaneseEngine()


def test_today_in_plain_speech_is_read_as_one_piece(engine: JapaneseEngine) -> None:
    assert read(engine, "今日は図書館が休みです")[0] == "今日(きょう)"


def test_today_in_formal_writing_is_marked(engine: JapaneseEngine) -> None:
    assert read(engine, "今日では珍しくありません")[0] == "今日(きょう)?"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("公園へ行った", "行(い)"),
        ("パンを買いに行った", "行(い)"),
        ("調査を行った", "行(おこな)?"),
        ("橋の上を行った", "行(おこな)?"),
    ],
)
def test_itta_is_marked_unless_the_words_around_settle_it(
    engine: JapaneseEngine, text: str, expected: str
) -> None:
    assert expected in read(engine, text)


@pytest.mark.parametrize(
    ("text", "piece"),
    [
        ("5分待ちます", "5分(ごふん)"),
        ("3本あります", "3本(さんぼん)"),
        ("一人で来ました", "一人(ひとり)"),
        ("三日かかりました", "三日(みっか)"),
        ("弟は20歳です", "20歳(はたち)?"),
        ("会費は1,200円です", "1,200円(せんにひゃくえん)"),
        ("４月に始まります", "４月(しがつ)"),
    ],
)
def test_a_number_and_its_counter_are_one_piece(
    engine: JapaneseEngine, text: str, piece: str
) -> None:
    assert piece in read(engine, text)


def test_a_number_before_a_unit_has_no_reading(engine: JapaneseEngine) -> None:
    assert not any(
        piece.startswith("5") and "(" in piece for piece in read(engine, "荷物は5kgです")
    )


@pytest.mark.parametrize(
    ("text", "piece"),
    [
        ("あの学生の方は元気です", "方(かた)"),
        ("この料理を作っている方です", "方(かた)"),
        ("歩いて行く方が安いです", "方(ほう)"),
        ("紅茶の方がいいです", "方(ほう)?"),
        ("駅の方へ歩きます", "方(ほう)?"),
    ],
)
def test_kata_and_hou(engine: JapaneseEngine, text: str, piece: str) -> None:
    assert piece in read(engine, text)


@pytest.mark.parametrize(
    ("text", "piece"),
    [
        ("安定している方 がいいです", "方(かた)?"),
        ("安定している方\u3000がいいです", "方(かた)?"),
        ("その方 へどうぞ", "方(ほう)?"),
    ],
)
def test_a_space_after_hou_does_not_hide_what_follows(
    engine: JapaneseEngine, text: str, piece: str
) -> None:
    assert piece in read(engine, text)


@pytest.mark.parametrize(
    ("text", "piece"),
    [("皆さん", "皆(みな)"), ("卵を食べる", "卵(たまご)"), ("星がきれい", "星(ほし)")],
)
def test_a_lone_kanji_with_a_usual_reading_is_not_marked(
    engine: JapaneseEngine, text: str, piece: str
) -> None:
    assert piece in read(engine, text)


def test_iu_is_never_yuu(engine: JapaneseEngine) -> None:
    assert "言(い)" in read(engine, "先生がそう言う")


def test_a_reading_covers_only_the_kanji(engine: JapaneseEngine) -> None:
    assert read(engine, "食べる") == ["食(た)", "べる"]
    assert read(engine, "取り引き") == ["取(と)", "り", "引(ひ)", "き"]


@pytest.mark.parametrize(
    ("surface", "reading", "kanji_read"),
    [
        ("読み方", "よみかた", ["よ", "かた"]),
        # "の" could end either kanji's reading, so the word stays whole.
        ("木の子の", "きのこのこの", ["きのこのこの"]),
    ],
)
def test_an_ambiguous_split_keeps_the_word_whole(
    surface: str, reading: str, kanji_read: list[str]
) -> None:
    assert [ruby.reading for ruby in split(surface, reading)] == kanji_read
