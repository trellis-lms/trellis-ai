"""What the translation worker reads and reports, independent of the provider."""

from dataclasses import dataclass
from enum import StrEnum

from trellis_core.json_types import JsonObject


class TranslationFailureCode(StrEnum):
    """Mirror of the backend's ``TranslationFailureCode``; every one is retried after a delay."""

    NOT_CONFIGURED = "NOT_CONFIGURED"
    OUTPUT_INVALID = "OUTPUT_INVALID"
    UPSTREAM_ERROR = "UPSTREAM_ERROR"


class TranslationOutcome(StrEnum):
    READY = "READY"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class TimedLine:
    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True, slots=True)
class TranslationJob:
    transcript_id: str
    source_language: str
    target_language: str


@dataclass(frozen=True, slots=True)
class WordMeaning:
    word: str
    """As written in the source line, so an editor can find it in the sentence."""
    meaning: str
    line_index: int


@dataclass(frozen=True, slots=True)
class TranslatedBatch:
    """One provider answer; the line indexes of ``words`` count from the start of the batch."""

    texts: tuple[str, ...]
    words: tuple[WordMeaning, ...] = ()


@dataclass(frozen=True, slots=True)
class TranslatedTranscript:
    lines: tuple[TimedLine, ...]
    words: tuple[WordMeaning, ...] = ()


@dataclass(frozen=True, slots=True)
class TranslationResult:
    outcome: TranslationOutcome
    lines: tuple[TimedLine, ...] = ()
    failure_code: TranslationFailureCode | None = None
    words: tuple[WordMeaning, ...] = ()
    include_words: bool = False
    """Whether the body carries ``words`` at all: a backend that does not read it gets none."""

    @classmethod
    def failed(cls, code: TranslationFailureCode) -> "TranslationResult":
        return cls(TranslationOutcome.FAILED, failure_code=code)

    def to_body(self) -> JsonObject:
        if self.outcome is TranslationOutcome.FAILED:
            code = self.failure_code or TranslationFailureCode.UPSTREAM_ERROR
            return {"outcome": self.outcome.value, "failureCode": code.value}
        body: JsonObject = {
            "outcome": self.outcome.value,
            "segments": [
                {"startMs": line.start_ms, "endMs": line.end_ms, "text": line.text}
                for line in self.lines
            ],
        }
        if self.include_words:
            body["words"] = [
                {"word": word.word, "meaning": word.meaning, "lineIndex": word.line_index}
                for word in self.words
            ]
        return body
