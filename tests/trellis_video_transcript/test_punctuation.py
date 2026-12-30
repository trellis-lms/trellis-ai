"""Restoring punctuation before joining, with a made-up model that knows where sentences end."""

import importlib.util
import re
import threading
import time
from collections.abc import Sequence

import pytest

from tests.trellis_video_transcript.fakes import REQUEST, FakeCatalog, youtube
from trellis_sdk.client import TrellisClient
from trellis_sdk.http import HttpClientConfig
from trellis_video_transcript import punctuation, worker
from trellis_video_transcript.config import VideoTranscriptConfig
from trellis_video_transcript.constants import PUNCTUATION_WINDOW_OVERLAP
from trellis_video_transcript.model import Captions, Segment, TrackKind
from trellis_video_transcript.punctuation import (
    ModelPunctuator,
    Piece,
    PiecePrediction,
    restore_lines,
)
from trellis_video_transcript.punctuation_model import load_punctuator
from trellis_video_transcript.sources.router import CaptionSourceRouter
from trellis_video_transcript.worker import VideoTranscriptWorker


class WordModel:
    """One piece per word; a full stop after each word of ``ends``, a capital on each of
    ``capitalised``."""

    def __init__(
        self,
        ends: Sequence[str] = (),
        capitalised: Sequence[str] = (),
        max_pieces: int = 100,
    ) -> None:
        self.ends = set(ends)
        self.capitalised = set(capitalised)
        self.max_pieces = max_pieces
        self.words: list[str] = []
        self.windows: list[int] = []

    def encode(self, text: str) -> list[Piece]:
        found = list(re.finditer(r"\s*\S+", text))
        self.words = [match.group().strip() for match in found]
        return [
            Piece(index, "\u2581" + self.words[index], match.start(), match.end())
            for index, match in enumerate(found)
        ]

    def predict(self, piece_ids: Sequence[int]) -> list[PiecePrediction]:
        self.windows.append(len(piece_ids))
        return [self._prediction(self.words[piece_id]) for piece_id in piece_ids]

    def _prediction(self, word: str) -> PiecePrediction:
        capital = word in self.capitalised
        return PiecePrediction(
            "", "." if word in self.ends else "", (False, capital, *[False] * len(word))
        )


def _lines(*texts: str) -> tuple[Segment, ...]:
    return tuple(Segment(i * 1000, i * 1000 + 1500, text) for i, text in enumerate(texts))


LINES = _lines("today it rains", "a lot we stay", "at home")
MODEL_ENDS = ("lot", "home")
BUDGET_S = 10.0


def _punctuator(model: WordModel) -> ModelPunctuator:
    return _prepared(ModelPunctuator(lambda: model, BUDGET_S))


def _prepared(punctuator: ModelPunctuator) -> ModelPunctuator:
    assert punctuator.prepare()
    return punctuator


def test_marks_and_capitals_go_into_the_lines_without_changing_words_or_times() -> None:
    model = WordModel(MODEL_ENDS, ["today", "we"])

    restored = _punctuator(model).restore(LINES, "en")

    assert [line.text for line in restored] == ["Today it rains", "a lot. We stay", "at home."]
    assert [(line.start_ms, line.end_ms) for line in restored] == [
        (line.start_ms, line.end_ms) for line in LINES
    ]


def test_a_mark_is_never_put_inside_a_word_or_next_to_another() -> None:
    class Halves(WordModel):
        def encode(self, text: str) -> list[Piece]:
            self.words = ["ho", "me", "so,"]
            return [
                Piece(0, "\u2581ho", 0, 2),
                Piece(1, "me", 2, 4),
                Piece(2, "\u2581so,", 4, 8),
            ]

    assert restore_lines(["home so,"], False, Halves(("ho", "so,"))) == ["home so,"]


def test_a_long_track_goes_through_overlapping_windows() -> None:
    words = [f"w{index}" for index in range(100)]
    model = WordModel(words, max_pieces=PUNCTUATION_WINDOW_OVERLAP + 8)

    restored = restore_lines([" ".join(words)], False, model)

    assert restored == [" ".join(f"{word}." for word in words)]
    assert max(model.windows) == model.max_pieces
    assert len(model.windows) > 1


@pytest.mark.parametrize(
    ("lines", "language"),
    [
        (_lines("It rains.", "We stay at home."), "en"),
        (LINES, "cy"),
    ],
    ids=["already punctuated", "language the model does not know"],
)
def test_a_track_that_needs_no_model_is_left_and_no_model_is_loaded(
    lines: tuple[Segment, ...], language: str
) -> None:
    model = WordModel()

    assert _punctuator(model).restore(lines, language) == lines
    assert len(model.windows) == 1  # the warm-up only


def test_a_request_never_loads_the_model() -> None:
    def load() -> WordModel:
        raise AssertionError("loaded")

    assert ModelPunctuator(load, BUDGET_S).restore(LINES, "en") == LINES


def test_a_model_that_cannot_load_leaves_the_track_and_the_worker_alone() -> None:
    def load() -> WordModel:
        raise OSError("no network")

    punctuator = ModelPunctuator(load, BUDGET_S)

    assert not punctuator.prepare()
    assert punctuator.restore(LINES, "en") == LINES


def test_preparation_runs_beside_the_requests_and_is_tried_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(punctuation, "PUNCTUATION_RETRY_FIRST_S", 0.01)
    download = threading.Event()
    attempts: list[str] = []

    def load() -> WordModel:
        attempts.append("load")
        if len(attempts) == 1:
            raise OSError("no network")
        assert download.wait(5)
        return WordModel(MODEL_ENDS)

    punctuator = ModelPunctuator(load, BUDGET_S)
    punctuator.start()
    assert punctuator.restore(LINES, "en") == LINES

    download.set()
    deadline = time.monotonic() + 5
    while punctuator.restore(LINES, "en") == LINES:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    punctuator.close()
    assert len(attempts) == 2


class TimedModel(WordModel):
    """Takes ``seconds`` of the made-up clock for each window."""

    def __init__(self, ends: Sequence[str], seconds: float) -> None:
        super().__init__(ends, max_pieces=PUNCTUATION_WINDOW_OVERLAP + 8)
        self.seconds = seconds
        self.now = 0.0

    def predict(self, piece_ids: Sequence[int]) -> list[PiecePrediction]:
        self.now += self.seconds
        return super().predict(piece_ids)


# 100 words in windows of 40 that share 32: nine windows.
LONG_WORDS = [f"w{index}" for index in range(100)]
LONG_LINES = _lines(*(" ".join(LONG_WORDS[start : start + 10]) for start in range(0, 100, 10)))
LONG_WINDOWS = 9


def _timed(model: TimedModel) -> tuple[Segment, ...]:
    punctuator = _prepared(ModelPunctuator(lambda: model, BUDGET_S, lambda: model.now))
    # The warm-up asked for words of its own; forget it.
    model.windows.clear()
    return punctuator.restore(LONG_LINES, "en")


def test_a_track_estimated_over_the_budget_stops_after_its_first_window() -> None:
    model = TimedModel(LONG_WORDS, BUDGET_S / LONG_WINDOWS * 1.1)

    assert _timed(model) == LONG_LINES
    assert len(model.windows) == 1


def test_a_track_that_turns_slow_is_delivered_without_half_its_marks() -> None:
    class Slowing(TimedModel):
        def predict(self, piece_ids: Sequence[int]) -> list[PiecePrediction]:
            self.seconds = 0.5 if len(self.windows) < 3 else 4.0
            return super().predict(piece_ids)

    model = Slowing(LONG_WORDS, 0.5)

    assert _timed(model) == LONG_LINES
    assert 1 < len(model.windows) < LONG_WINDOWS


def test_a_track_within_the_budget_is_punctuated_to_the_end() -> None:
    model = TimedModel(LONG_WORDS, BUDGET_S / LONG_WINDOWS * 0.9)

    restored = _timed(model)

    assert len(model.windows) == LONG_WINDOWS
    assert restored[-1].text.endswith("w99.")


def test_one_track_at_a_time_reaches_the_model_and_none_waits_past_its_budget() -> None:
    entered = threading.Event()
    release = threading.Event()

    class Held(WordModel):
        calls = 0

        def predict(self, piece_ids: Sequence[int]) -> list[PiecePrediction]:
            self.calls += 1
            if self.calls == 2:  # the first request; the call before is the warm-up
                entered.set()
                assert release.wait(5)
            return super().predict(piece_ids)

    model = Held(MODEL_ENDS)
    punctuator = _prepared(ModelPunctuator(lambda: model, 0.05))
    first = threading.Thread(target=punctuator.restore, args=(LINES, "en"))
    first.start()
    assert entered.wait(5)

    assert punctuator.restore(LINES, "en") == LINES
    assert model.calls == 2

    release.set()
    first.join(5)


def _fetch(captions: Captions, punctuator: ModelPunctuator | None) -> list[str]:
    router = CaptionSourceRouter(FakeCatalog(youtube(captions)), punctuator=punctuator)
    return [line.text for line in router.fetch(REQUEST).segments]


@pytest.mark.parametrize(
    ("kind", "kind_is_known", "restored"),
    [
        (TrackKind.GENERATED, True, True),
        (TrackKind.MANUAL, False, True),
        (TrackKind.MANUAL, True, False),
    ],
    ids=["automatic", "source does not say", "uploaded"],
)
def test_sentences_are_joined_from_the_restored_marks_where_captions_may_be_automatic(
    kind: TrackKind, kind_is_known: bool, restored: bool
) -> None:
    captions = Captions(kind, "en", LINES, None, kind_is_known=kind_is_known)

    texts = _fetch(captions, _punctuator(WordModel(MODEL_ENDS)))

    expected = (
        ["today it rains a lot.", "we stay at home."]
        if restored
        else ["today it rains a lot we stay at home"]
    )
    assert texts == expected


def test_without_a_punctuator_the_track_is_joined_as_before() -> None:
    captions = Captions(TrackKind.GENERATED, "en", LINES, None)

    assert _fetch(captions, None) == ["today it rains a lot we stay at home"]


@pytest.mark.parametrize(
    ("installed", "telemetry_off", "loaded"),
    [(True, "1", True), (False, "1", False), (True, None, False), (True, "0", False)],
    ids=["ready", "no runtime", "telemetry not set", "telemetry on"],
)
def test_a_punctuator_needs_the_runtime_with_its_telemetry_off(
    monkeypatch: pytest.MonkeyPatch, installed: bool, telemetry_off: str | None, loaded: bool
) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: name if installed else None)
    if telemetry_off is None:
        monkeypatch.delenv("ORT_DISABLE_TELEMETRY", raising=False)
    else:
        monkeypatch.setenv("ORT_DISABLE_TELEMETRY", telemetry_off)

    assert (load_punctuator(BUDGET_S) is not None) is loaded


@pytest.mark.parametrize(
    "settings", [{"restore_punctuation": False}, {"join_sentences": False}], ids=["off", "no join"]
)
def test_the_worker_loads_no_punctuator_when_switched_off(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, bool]
) -> None:
    def load(budget_s: float) -> None:
        raise AssertionError("asked for")

    monkeypatch.setattr(worker, "load_punctuator", load)
    config = VideoTranscriptConfig.model_validate({"control": "local", **settings})

    client = TrellisClient(
        HttpClientConfig.model_validate({"base_url": "http://backend.example.test"})
    )

    VideoTranscriptWorker._router(config, client).close()
