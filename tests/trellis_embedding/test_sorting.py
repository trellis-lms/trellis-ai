"""Every video with something to read gets a kind and a topic; only a clear lead is sure."""

import pytest

from tests.trellis_embedding.fakes import (
    SPOKEN,
    FakeEmbedder,
    FakeVocabulary,
    video,
)
from trellis_embedding.video_public_sort.classifier import VideoClassifier
from trellis_embedding.video_public_sort.kinds import KIND_DESCRIPTIONS
from trellis_embedding.video_public_sort.language import LangidDetector
from trellis_embedding.video_public_sort.level import LevelEstimator
from trellis_embedding.video_public_sort.model import Outcome, VideoKind
from trellis_embedding.video_public_sort.sorter import VideoSorter
from trellis_embedding.video_public_sort.topics import TOPIC_DESCRIPTIONS
from trellis_sdk.generated.models.common import Level, Topic
from trellis_sdk.generated.models.public_video import RecordVideoGroupsRequest


def _classifier(**scores: float) -> VideoClassifier:
    return VideoClassifier(FakeEmbedder(scores), kind_margin=0.11, topic_margin=0.1)


def test_every_kind_and_topic_of_the_contract_can_be_chosen() -> None:
    assert set(KIND_DESCRIPTIONS) == set(VideoKind)
    assert set(TOPIC_DESCRIPTIONS) == set(Topic)
    for kind in VideoKind:
        RecordVideoGroupsRequest.model_validate({"kind": kind})


def test_a_clear_lead_is_sorted() -> None:
    found = _classifier(VLOG=0.6, TALK=0.4, HOME=0.6, FOOD=0.3).classify(video())

    assert (found.outcome, found.kind, found.topic) == (Outcome.SORTED, VideoKind.VLOG, Topic.HOME)


@pytest.mark.parametrize(("talk", "food"), [(0.55, 0.3), (0.4, 0.55)])
def test_a_close_call_is_still_answered_as_a_guess(talk: float, food: float) -> None:
    found = _classifier(VLOG=0.6, TALK=talk, HOME=0.6, FOOD=food).classify(video())

    assert (found.outcome, found.kind, found.topic) == (Outcome.GUESSED, VideoKind.VLOG, Topic.HOME)
    assert [score.answer for score in found.topics] == [Topic.HOME, Topic.FOOD]


def test_too_little_speech_is_guessed_from_the_title_alone() -> None:
    embedder = FakeEmbedder({"SONG": 1.0, "ARTS": 1.0})
    classifier = VideoClassifier(embedder, kind_margin=0.11, topic_margin=0.1)

    found = classifier.classify(video(text="[music] " * 100 + "Yeah."))

    assert (found.outcome, found.topic, found.title_only) == (Outcome.GUESSED, Topic.ARTS, True)
    assert not any("Yeah" in query for query in embedder.queries)


def test_speech_without_a_title_is_a_guess() -> None:
    found = _classifier(SONG=1.0, ARTS=1.0).classify(video(title=""))

    assert (found.outcome, found.topic) == (Outcome.GUESSED, Topic.ARTS)


def test_without_a_title_and_speech_nothing_can_be_sorted() -> None:
    found = _classifier(SONG=1.0, ARTS=1.0).classify(video(title=" ", text="Yeah."))

    assert (found.outcome, found.kind, found.topic) == (Outcome.NOT_SORTABLE, None, None)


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
