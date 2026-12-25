"""What the translation worker reads and reports, independent of the provider."""

from dataclasses import dataclass
from enum import StrEnum

from trellis_core.json_types import JsonObject
from trellis_video_transcript.translation.constants import (
    MAX_MEANING_CHARS,
    MAX_TRANSCRIPT_WORDS,
    MAX_WORD_CHARS,
)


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


def fits_backend_text(text: str, max_chars: int) -> bool:
    """Whether the backend takes ``text``, already trimmed, as a word or a meaning."""
    # It counts UTF-16 code units, and its database refuses NUL and lone surrogates.
    if "\0" in text or any("\ud800" <= char <= "\udfff" for char in text):
        return False
    return 0 < len(text.encode("utf-16-le")) // 2 <= max_chars


def _sendable_words(words: tuple[WordMeaning, ...], line_count: int) -> list[WordMeaning]:
    # One word outside the backend's limits would make it refuse the whole translation.
    kept: dict[tuple[str, int], WordMeaning] = {}
    for entry in words:
        word, meaning = entry.word.strip(), entry.meaning.strip()
        if (
            0 <= entry.line_index < line_count
            and fits_backend_text(word, MAX_WORD_CHARS)
            and fits_backend_text(meaning, MAX_MEANING_CHARS)
        ):
            key = (word.casefold(), entry.line_index)
            kept.setdefault(key, WordMeaning(word, meaning, entry.line_index))
    return list(kept.values())[:MAX_TRANSCRIPT_WORDS]


@dataclass(frozen=True, slots=True)
class TranslationResult:
    outcome: TranslationOutcome
    lines: tuple[TimedLine, ...] = ()
    failure_code: TranslationFailureCode | None = None
    words: tuple[WordMeaning, ...] = ()
    include_words: bool = False
    """Whether the body carries ``words`` at all: false when word meanings are switched off."""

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
                for word in _sendable_words(self.words, len(self.lines))
            ]
        return body
