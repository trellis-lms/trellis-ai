"""Restores sentence punctuation and capitals in caption tracks that have none.

A model only says where marks and capitals go. They are written into the caption's own text, so no
word can be changed, dropped or added.
"""

import threading
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Final, Protocol

from trellis_core.errors import ConfigurationError
from trellis_core.logs import get_logger
from trellis_video_transcript.constants import (
    MAX_SEGMENT_TEXT_CHARS,
    PUNCTUATION_LANGUAGES,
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


class ModelPunctuator:
    """Loads the model on the first track that needs it and keeps it."""

    def __init__(self, load: Callable[[], TokenModel]) -> None:
        self._load = load
        self._model: TokenModel | None = None
        self._lock = threading.Lock()

    def restore(self, segments: Sequence[Segment], language: str) -> tuple[Segment, ...]:
        original = tuple(segments)
        base = base_language(language)
        if (
            not original
            or base not in PUNCTUATION_LANGUAGES
            or is_punctuated(original, base in UNSPACED_LANGUAGES)
        ):
            return original
        try:
            texts = restore_lines(
                [line.text for line in original], base in UNSPACED_LANGUAGES, self._loaded()
            )
        # The download and the runtime raise their own types; a transcript without punctuation is
        # still usable, so none of them may fail the request.
        except Exception as error:  # noqa: BLE001
            _log.warning("punctuation not restored", error=type(error).__name__)
            return original
        return tuple(replace(line, text=text) for line, text in zip(original, texts, strict=True))

    def _loaded(self) -> TokenModel:
        with self._lock:
            if self._model is None:
                self._model = self._load()
            return self._model


def restore_lines(lines: Sequence[str], unspaced: bool, model: TokenModel) -> list[str]:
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
    for piece, prediction in zip(pieces, _predict(model, pieces), strict=True):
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


def _predict(model: TokenModel, pieces: Sequence[Piece]) -> list[PiecePrediction]:
    """Long texts go through overlapping windows; each keeps its middle, where the model has
    context on both sides."""
    size = model.max_pieces
    margin = PUNCTUATION_WINDOW_OVERLAP // 2
    ids = [piece.piece_id for piece in pieces]
    predictions: list[PiecePrediction] = []
    start = 0
    while len(predictions) < len(ids):
        window = ids[start : start + size]
        last = start + size >= len(ids)
        end = len(window) if last else size - margin
        predictions.extend(model.predict(window)[len(predictions) - start : end])
        start += size - PUNCTUATION_WINDOW_OVERLAP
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
