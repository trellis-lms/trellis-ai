"""An unclear video gets no group."""

import pytest

from tests.trellis_video_public_sort.fakes import SPOKEN, FakeEmbedder, FakeVocabulary, video
from trellis_sdk.generated.models.common import Topic
from trellis_sdk.generated.models.public_video import Level, RecordVideoGroupsRequest
from trellis_video_public_sort.classifier import VideoClassifier
from trellis_video_public_sort.kinds import KIND_DESCRIPTIONS
from trellis_video_public_sort.language import LangidDetector
from trellis_video_public_sort.level import LevelEstimator
from trellis_video_public_sort.model import VideoKind
from trellis_video_public_sort.sorter import VideoSorter
from trellis_video_public_sort.topics import TOPIC_DESCRIPTIONS


def _classifier(**scores: float) -> VideoClassifier:
    return VideoClassifier(FakeEmbedder(scores), kind_margin=0.11, topic_margin=0.1)


def test_every_kind_and_topic_of_the_contract_can_be_chosen() -> None:
    assert set(KIND_DESCRIPTIONS) == set(VideoKind)
    assert set(TOPIC_DESCRIPTIONS) == set(Topic)
    for kind in VideoKind:
        RecordVideoGroupsRequest.model_validate({"kind": kind})


def test_a_clear_lead_gets_the_group() -> None:
    assert _classifier(VLOG=0.6, TALK=0.4, HOME=0.6, FOOD=0.3).classify(video()) == (
        VideoKind.VLOG,
        Topic.HOME,
    )


def test_a_close_call_gets_no_group() -> None:
    scores = _classifier(VLOG=0.6, TALK=0.55, HOME=0.6, FOOD=0.55)

    assert scores.classify(video()) == (None, None)


@pytest.mark.parametrize(("title", "text"), [("", SPOKEN), ("A title", "[music] " * 100 + "Yeah.")])
def test_a_video_without_a_title_or_speech_is_not_classified(title: str, text: str) -> None:
    assert _classifier(SONG=1.0, ARTS=1.0).classify(video(title=title, text=text)) == (None, None)


@pytest.mark.parametrize(
    ("words", "minutes", "language", "common", "expected"),
    [
        (160, 1, "it", frozenset(), Level.C1),
        (140, 1, "it", frozenset(), None),
        (160, 1, "it", frozenset({"parola"}), None),
        (160, 1, "ja", frozenset(), None),
        (90, 0.5, "it", frozenset(), None),
    ],
    ids=["fast and rare", "slower", "everyday words", "unmeasured language", "too few words"],
)
def test_a_level_needs_both_signals(
    words: int, minutes: float, language: str, common: frozenset[str], expected: Level | None
) -> None:
    estimator = LevelEstimator(FakeVocabulary(common))
    sample = video(text="parola " * words, language=language, sample_end_ms=int(minutes * 60_000))

    assert estimator.estimate(sample) == expected


def test_the_language_is_the_base_subtag_of_the_text() -> None:
    assert LangidDetector().detect(SPOKEN) == "it"


@pytest.mark.parametrize("text", ["Ciao.", "[Musica] " * 60])
def test_too_little_text_has_no_language(text: str) -> None:
    assert LangidDetector().detect(text) is None


@pytest.mark.parametrize(("manual", "expected"), [(False, "it"), (True, None)])
def test_only_an_automatic_track_tells_the_spoken_language(
    manual: bool, expected: str | None
) -> None:
    sorter = VideoSorter(_classifier(), LevelEstimator(FakeVocabulary()), LangidDetector())

    assert sorter.sort(video(manual_captions=manual)).spoken_language == expected
