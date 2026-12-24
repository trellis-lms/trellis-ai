"""What the worker reads and reports, independent of the language engines."""

from dataclasses import dataclass
from enum import StrEnum

from trellis_core.json_types import JsonObject, JsonValue
from trellis_transcript_readings.constants import ENGINE_VERSION


class ReadingFailureCode(StrEnum):
    """Mirror of the backend's ``ReadingFailureCode``."""

    UNSUPPORTED_SCRIPT = "UNSUPPORTED_SCRIPT"
    """Final for an engine version: only for text in a script that has no readings."""
    OUTPUT_INVALID = "OUTPUT_INVALID"
    ENGINE_ERROR = "ENGINE_ERROR"


class ReadingOutcome(StrEnum):
    READY = "READY"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class Kana:
    kana: str


@dataclass(frozen=True, slots=True)
class Mandarin:
    """Both notations come from one syllable, so a learner can switch between them."""

    pinyin: str
    zhuyin: str


type Reading = Kana | Mandarin


@dataclass(frozen=True, slots=True)
class Piece:
    text: str
    reading: Reading | None = None
    uncertain: bool = False

    def to_body(self) -> JsonObject:
        body: JsonObject = {"text": self.text}
        match self.reading:
            case Kana(kana):
                body["readings"] = {"kana": kana}
            case Mandarin(pinyin, zhuyin):
                body["readings"] = {"pinyin": pinyin, "zhuyin": zhuyin}
        if self.uncertain:
            body["uncertain"] = True
        return body


@dataclass(frozen=True, slots=True)
class Line:
    """The pieces of one transcript line; joined they are its text."""

    pieces: tuple[Piece, ...]


@dataclass(frozen=True, slots=True)
class ReadingsJob:
    transcript_id: str
    language: str


@dataclass(frozen=True, slots=True)
class ReadingsResult:
    outcome: ReadingOutcome
    lines: tuple[Line, ...] = ()
    failure_code: ReadingFailureCode | None = None

    @classmethod
    def ready(cls, lines: tuple[Line, ...]) -> "ReadingsResult":
        return cls(ReadingOutcome.READY, lines=lines)

    @classmethod
    def failed(cls, code: ReadingFailureCode) -> "ReadingsResult":
        return cls(ReadingOutcome.FAILED, failure_code=code)

    def to_body(self) -> JsonObject:
        if self.outcome is ReadingOutcome.FAILED:
            code = self.failure_code or ReadingFailureCode.ENGINE_ERROR
            return {"outcome": self.outcome.value, "failureCode": code.value}
        lines: list[JsonValue] = [
            {"pieces": [piece.to_body() for piece in line.pieces]} for line in self.lines
        ]
        return {"outcome": self.outcome.value, "engineVersion": ENGINE_VERSION, "lines": lines}
