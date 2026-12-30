"""Restores sentence punctuation and capitals in caption tracks that have none.

A model only says where marks and capitals go. They are written into the caption's own text, so no
word can be changed, dropped or added.
"""

import math
import threading
import time
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Final, Protocol

from trellis_core.errors import ConfigurationError
from trellis_core.logs import get_logger
from trellis_video_transcript.constants import (
    MAX_SEGMENT_TEXT_CHARS,
    PUNCTUATION_LANGUAGES,
    PUNCTUATION_RETRY_FIRST_S,
    PUNCTUATION_RETRY_MAX_S,
    PUNCTUATION_WARM_UP_TEXT,
    PUNCTUATION_WINDOW_OVERLAP,
    UNSPACED_LANGUAGES,
)
from trellis_video_transcript.model import Segment
from trellis_video_transcript.sources.segments import base_language, is_punctuated

_log = get_logger(__name__)

# SentencePiece writes the space before a word as this character, and counts it as a character.
_WORD_START: Final = "\u2581"


@dataclass(frozen=True)
class Piece:
    """One subword of the model's tokenizer and where it stands in the text."""

    piece_id: int
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class PiecePrediction:
    before: str
    """A mark to put in front of the piece, or empty."""
    after: str
    capitals: tuple[bool, ...]
    """One flag per character of the piece."""


class TokenModel(Protocol):
    @property
    def max_pieces(self) -> int: ...

    def encode(self, text: str) -> Sequence[Piece]: ...

    def predict(self, piece_ids: Sequence[int]) -> Sequence[PiecePrediction]:
        """One prediction per id; at most ``max_pieces`` ids."""
        ...


class Punctuator(Protocol):
    def restore(self, segments: Sequence[Segment], language: str) -> tuple[Segment, ...]:
        """The same lines with the same times, punctuated where the track had no punctuation."""
        ...

    def close(self) -> None: ...


class OverBudgetError(Exception):
    """The track would take longer than a learner should wait."""

    def __init__(self, done: int, windows: int) -> None:
        super().__init__(done, windows)
        self.done = done
        self.windows = windows


class ModelPunctuator:
    """Punctuates within a time budget, all of a track or none of it.

    The model is prepared away from any request (see :meth:`start`): until it is there, tracks go
    out as they came. Lines never change after they are delivered, so nothing is punctuated later.
    """

    def __init__(
        self,
        load: Callable[[], TokenModel],
        budget_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._load = load
        self._budget_s = budget_s
        self._clock = clock
        self._model: TokenModel | None = None
        # One track at a time: each inference already uses every CPU the worker has, and tracks
        # sharing them would all run over their budgets.
        self._turn = threading.Lock()
        self._closed = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Prepares the model on a thread of its own, trying again after a failure."""
        if self._thread is None:
            # A daemon: a download in progress must not hold up a stopping worker.
            self._thread = threading.Thread(
                target=self._prepare_until_ready, name="punctuation-model", daemon=True
            )
            self._thread.start()

    def close(self) -> None:
        self._closed.set()

    def prepare(self) -> bool:
        """Loads the model, downloading it if need be, and runs it once so that the first track
        does not pay for that. ``False`` when it could not; no failure here reaches the worker."""
        started = self._clock()
        try:
            model = self._load()
            warm = self._clock()
            pieces = model.encode(PUNCTUATION_WARM_UP_TEXT)[: model.max_pieces]
            model.predict([piece.piece_id for piece in pieces])
        # The download and the runtime raise their own types.
        except Exception as error:  # noqa: BLE001
            _log.warning("punctuation model not prepared", error=type(error).__name__)
            return False
        self._model = model
        ready = self._clock()
        _log.info(
            "punctuation model ready",
            seconds=_seconds(ready - started),
            warm_up_seconds=_seconds(ready - warm),
        )
        return True

    def _prepare_until_ready(self) -> None:
        delay_s = PUNCTUATION_RETRY_FIRST_S
        while not self._closed.is_set() and not self.prepare():
            self._closed.wait(delay_s)
            delay_s = min(delay_s * 2, PUNCTUATION_RETRY_MAX_S)

    def restore(self, segments: Sequence[Segment], language: str) -> tuple[Segment, ...]:
        original = tuple(segments)
        base = base_language(language)
        if (
            not original
            or base not in PUNCTUATION_LANGUAGES
            or is_punctuated(original, base in UNSPACED_LANGUAGES)
        ):
            return original
        model = self._model
        if model is None:
            _log.info("punctuation skipped, model not ready")
            return original
        started = self._clock()
        if not self._turn.acquire(timeout=self._budget_s):
            _log.info(
                "punctuation skipped, the model stayed busy for the whole budget",
                seconds=_seconds(self._clock() - started),
                budget_seconds=self._budget_s,
            )
            return original
        try:
            texts = restore_lines(
                [line.text for line in original],
                base in UNSPACED_LANGUAGES,
                model,
                Budget(self._budget_s, self._clock, started),
            )
        except OverBudgetError as over:
            _log.info(
                "punctuation skipped, over its time budget",
                seconds=_seconds(self._clock() - started),
                budget_seconds=self._budget_s,
                windows_done=over.done,
                windows=over.windows,
            )
            return original
        # The runtime raises its own types; a transcript without punctuation is still usable.
        except Exception as error:  # noqa: BLE001
            _log.warning("punctuation not restored", error=type(error).__name__)
            return original
        finally:
            self._turn.release()
        _log.info("punctuation restored", seconds=_seconds(self._clock() - started))
        return tuple(replace(line, text=text) for line, text in zip(original, texts, strict=True))


def _seconds(value: float) -> float:
    return round(value, 3)


class Budget:
    def __init__(self, budget_s: float, clock: Callable[[], float], started: float) -> None:
        self._budget_s = budget_s
        self._clock = clock
        self._running_since = clock()
        self._waited_s = self._running_since - started

    def check(self, done: int, windows: int) -> None:
        """Raises when the wait, and the windows so far, say that the track will not fit."""
        per_window_s = (self._clock() - self._running_since) / done
        if self._waited_s + per_window_s * windows > self._budget_s:
            raise OverBudgetError(done, windows)


def restore_lines(
    lines: Sequence[str], unspaced: bool, model: TokenModel, budget: Budget | None = None
) -> list[str]:
    """``lines`` with marks and capitals; a line whose words would differ is returned as it was."""
    if model.max_pieces <= PUNCTUATION_WINDOW_OVERLAP:
        raise ConfigurationError("the punctuation window is smaller than its overlap")
    separator = "" if unspaced else " "
    text = separator.join(lines)
    # The model is trained on lower case. Kept character by character so offsets stay the same.
    lowered = "".join(low if len(low := char.lower()) == 1 else char for char in text)
    pieces = model.encode(lowered)
    before: dict[int, str] = {}
    after: dict[int, str] = {}
    capitals: set[int] = set()
    for piece, prediction in zip(pieces, _predict(model, pieces, budget), strict=True):
        start = piece.start
        while start < piece.end and text[start].isspace():
            start += 1
        if start >= piece.end:
            continue
        skipped = 1 if piece.text.startswith(_WORD_START) else 0
        capitals.update(
            start + index - skipped
            for index, capital in enumerate(prediction.capitals[: len(piece.text)])
            if capital and skipped <= index < piece.end - start + skipped
        )
        if prediction.before and _opens_word(text, start, unspaced):
            before[start] = prediction.before
        if prediction.after and _closes_word(text, piece.end - 1, unspaced):
            after[piece.end - 1] = prediction.after

    restored: list[str] = []
    offset = 0
    for line in lines:
        characters: list[str] = []
        for index, char in enumerate(line, start=offset):
            upper = char.upper()
            characters.append(
                before.get(index, "")
                + (upper if index in capitals and len(upper) == 1 else char)
                + after.get(index, "")
            )
        new = "".join(characters)
        same = _words(new) == _words(line) and len(new) <= MAX_SEGMENT_TEXT_CHARS
        restored.append(new if same else line)
        offset += len(line) + len(separator)
    return restored


def _predict(
    model: TokenModel, pieces: Sequence[Piece], budget: Budget | None
) -> list[PiecePrediction]:
    """Long texts go through overlapping windows; each keeps its middle, where the model has
    context on both sides."""
    size = model.max_pieces
    margin = PUNCTUATION_WINDOW_OVERLAP // 2
    ids = [piece.piece_id for piece in pieces]
    step = size - PUNCTUATION_WINDOW_OVERLAP
    windows = 1 + max(0, math.ceil((len(ids) - size) / step))
    predictions: list[PiecePrediction] = []
    start = 0
    done = 0
    while len(predictions) < len(ids):
        window = ids[start : start + size]
        last = start + size >= len(ids)
        end = len(window) if last else size - margin
        predictions.extend(model.predict(window)[len(predictions) - start : end])
        start += step
        done += 1
        if budget is not None and not last:
            budget.check(done, windows)
    return predictions


def _opens_word(text: str, index: int, unspaced: bool) -> bool:
    if _is_mark(text[index]):
        return False
    return index == 0 or text[index - 1].isspace() or unspaced


def _closes_word(text: str, index: int, unspaced: bool) -> bool:
    """Whether a mark may follow this character: never inside a word, never next to another mark."""
    if _is_mark(text[index]):
        return False
    if index + 1 == len(text):
        return True
    following = text[index + 1]
    return following.isspace() or (unspaced and not _is_mark(following))


def _is_mark(char: str) -> bool:
    return unicodedata.category(char).startswith("P")


def _words(text: str) -> str:
    return "".join(char for char in text.casefold() if not _is_mark(char))
