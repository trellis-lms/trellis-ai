"""Caption lines joined into whole sentences: where a sentence closes, and what the limits allow."""

import pytest

from tests.trellis_video_transcript.fakes import REQUEST, FakeCatalog, youtube
from trellis_video_transcript.config import VideoTranscriptConfig
from trellis_video_transcript.constants import MAX_SEGMENT_TEXT_CHARS, MAX_TOTAL_TEXT_CHARS
from trellis_video_transcript.model import Captions, Segment, TrackKind, TranscriptRequest
from trellis_video_transcript.sources.router import CaptionSourceRouter
from trellis_video_transcript.sources.segments import (
    apply_groups,
    join_sentences,
    split_at_sentence_ends,
)


def _lines(*texts: str, length_ms: int = 1000, gap_ms: int = 0) -> tuple[Segment, ...]:
    step = length_ms + gap_ms
    return tuple(
        Segment(index * step, index * step + length_ms, text) for index, text in enumerate(texts)
    )


def _joined(segments: tuple[Segment, ...], language: str = "en") -> list[str]:
    groups = join_sentences(segments, language)
    return [line.text for line in apply_groups(segments, groups, language)]


def _fetch(
    captions: Captions, request: TranscriptRequest = REQUEST, *, whole_sentences: bool = True
) -> Captions:
    router = CaptionSourceRouter(FakeCatalog(youtube(captions)), whole_sentences=whole_sentences)
    return router.fetch(request)


def test_a_punctuated_track_closes_at_each_sentence_end() -> None:
    lines = _lines("This is the first", "sentence. And", "here ends it!", "Version 3.5 is", "out?")

    assert join_sentences(lines, "en") == ((0, 3), (3, 5))
    joined = apply_groups(lines, join_sentences(lines, "en"), "en")
    assert joined[0] == Segment(0, 3000, "This is the first sentence. And here ends it!")


@pytest.mark.parametrize("ending", ['done."', "done.)", "done?\u201d", "done\u3002\u300d"])
def test_a_closer_after_the_mark_still_ends_the_sentence(ending: str) -> None:
    assert _joined(_lines(ending, "next")) == [ending, "next"]


def test_an_unpunctuated_track_is_cut_at_a_pause() -> None:
    before = _lines("so today we", "are going to")
    after = Segment(2800, 3800, "talk about rain")

    assert _joined((*before, after)) == ["so today we are going to", "talk about rain"]
    assert len(_joined((*before, Segment(2799, 3800, "talk about rain")))) == 1


def test_an_unpunctuated_track_is_cut_at_the_word_cap() -> None:
    lines = _lines(*["one two three four five"] * 6)

    assert join_sentences(lines, "en") == ((0, 4), (4, 6))


def test_an_unpunctuated_track_is_cut_at_the_duration_cap() -> None:
    assert join_sentences(_lines("a", "b", "c", length_ms=4000), "en") == ((0, 2), (2, 3))


def test_a_punctuated_track_keeps_a_long_sentence_whole() -> None:
    lines = _lines(*["one two three four five"] * 4, "and the end.", length_ms=2800)

    assert join_sentences(lines, "en") == ((0, 5),)


def test_a_stray_mark_does_not_make_a_track_punctuated() -> None:
    lines = _lines("okay.", *["one two three four five"] * 10)

    assert join_sentences(lines, "en")[1] == (1, 5)


@pytest.mark.parametrize("language", ["zh", "zh-Hant", "ja"])
def test_unspaced_languages_join_without_spaces_and_count_characters(language: str) -> None:
    text = "\u4eca\u5929" * 8

    assert _joined(_lines(text, text, text), language) == [text + text, text]


def test_a_joined_segment_stays_within_the_text_limit() -> None:
    half = "x" * (MAX_SEGMENT_TEXT_CHARS // 2)

    assert _joined(_lines(half, half)) == [half, half]


def test_the_added_spaces_do_not_pass_the_total_limit() -> None:
    lines = _lines(*["x" * 500] * (MAX_TOTAL_TEXT_CHARS // 500), length_ms=100)

    joined = apply_groups(lines, join_sentences(lines, "en"), "en")

    assert sum(len(line.text) for line in joined) <= MAX_TOTAL_TEXT_CHARS


def test_a_line_is_split_where_a_sentence_ends_inside_it() -> None:
    # The first line stays on screen past the second one's start, which is where it stops.
    lines = (Segment(0, 9000, "it is 3.5. And then"), Segment(1900, 4000, "we left"))

    assert split_at_sentence_ends(lines) == (
        Segment(0, 1100, "it is 3.5."),
        Segment(1100, 9000, "And then"),
        lines[1],
    )


def test_a_full_width_mark_splits_without_a_space() -> None:
    line = Segment(0, 1000, "\u597d\u3002\u300d\u8d70\u5427")

    assert [part.text for part in split_at_sentence_ends((line,))] == [
        "\u597d\u3002\u300d",
        "\u8d70\u5427",
    ]


def test_time_on_screen_after_the_next_line_starts_does_not_count() -> None:
    lines = (
        Segment(0, 9000, "and so on"),
        Segment(3000, 12_000, "and so on"),
        Segment(6000, 9000, "and so on"),
    )

    assert join_sentences(lines, "en") == ((0, 3),)


def _rolling(*lines: tuple[int, str]) -> tuple[Segment, ...]:
    return tuple(Segment(at, at + 8000, text) for at, text in lines)


def test_a_silence_hidden_by_overlapping_lines_is_estimated_from_the_pace() -> None:
    # Four words a line at 250 ms a word; the third line is followed by 600 ms of silence.
    words = "one two three four"
    lines = _rolling((0, words), (1000, words), (2000, words), (3600, words), (4600, words))

    assert join_sentences(lines, "en") == ((0, 3), (3, 5))


def test_no_pause_is_estimated_in_a_punctuated_track() -> None:
    words = "one two three four."
    lines = _rolling((0, "one two three four"), (1000, words), (2000, "one two"), (4000, words))

    assert join_sentences(lines, "en") == ((0, 2), (2, 4))


def test_a_translated_line_is_never_split() -> None:
    source = _lines("Yes. I", "do.")
    translation = _lines("S\u00ed. Yo", "s\u00ed.")

    fetched = _fetch(Captions(TrackKind.MANUAL, "en", source, translation))
    alone = _fetch(Captions(TrackKind.MANUAL, "en", source, None))

    assert [line.text for line in fetched.segments] == ["Yes. I do."]
    assert [line.text for line in alone.segments] == ["Yes.", "I do."]


def test_a_joined_segment_stops_where_the_next_one_starts() -> None:
    lines = _rolling((0, "done."), (2000, "next."), (2100, "last."))

    joined = apply_groups(lines, join_sentences(lines, "en"), "en")

    # The second would be 100 ms long, so it keeps the floor; the last has nothing after it.
    assert [(line.start_ms, line.end_ms) for line in joined] == [
        (0, 2000),
        (2000, 2300),
        (2100, 10_100),
    ]


def test_a_translation_takes_the_clipped_ends_of_its_source() -> None:
    source = _rolling((0, "Yes."), (2000, "No."))
    translation = (Segment(0, 9000, "S\u00ed."), Segment(2000, 3000, "No."))

    fetched = _fetch(Captions(TrackKind.MANUAL, "en", source, translation))

    assert fetched.translation is not None
    assert [line.end_ms for line in fetched.segments] == [2000, 10_000]
    assert [line.end_ms for line in fetched.translation] == [2000, 10_000]


SOURCE = _lines("I like", "green tea.", "Me too.")


def test_a_source_delivers_joined_captions_and_the_matching_translation() -> None:
    translation = _lines("\u6211\u559c\u6b22", "\u7eff\u8336\u3002", "\u6211\u4e5f\u662f\u3002")
    captions = Captions(TrackKind.MANUAL, "en", SOURCE, translation)

    fetched = _fetch(captions, TranscriptRequest("1", "abcdefghijk", "en", "zh-Hans"))

    assert [line.text for line in fetched.segments] == ["I like green tea.", "Me too."]
    assert fetched.translation is not None
    assert [line.text for line in fetched.translation] == [
        "\u6211\u559c\u6b22\u7eff\u8336\u3002",
        "\u6211\u4e5f\u662f\u3002",
    ]


@pytest.mark.parametrize(
    "translation",
    [
        _lines("uno", "dos"),
        _lines("uno", "dos", "tres", length_ms=900),
    ],
)
def test_a_translation_with_other_lines_is_dropped(translation: tuple[Segment, ...]) -> None:
    fetched = _fetch(Captions(TrackKind.GENERATED, "en", SOURCE, translation))

    assert len(fetched.segments) == 2
    assert fetched.translation is None


def test_the_switch_leaves_the_lines_as_delivered() -> None:
    translation = _lines("uno", "dos")
    captions = Captions(TrackKind.MANUAL, "en", SOURCE, translation)

    fetched = _fetch(captions, whole_sentences=False)

    assert (fetched.segments, fetched.translation) == (SOURCE, translation)


def test_joining_is_on_unless_turned_off() -> None:
    assert VideoTranscriptConfig().join_sentences
