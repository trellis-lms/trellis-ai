"""The worker's own vocabulary. Wire shapes of the result body are produced in :meth:`to_body`."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Self

from trellis_core.json_types import JsonObject, JsonValue


class Outcome(StrEnum):
    READY = "READY"
    FAILED = "FAILED"


class FailureCode(StrEnum):
    """``failureCode`` of the result body (backend contract)."""

    NO_CAPTIONS = "NO_CAPTIONS"
    VIDEO_UNAVAILABLE = "VIDEO_UNAVAILABLE"
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    LANGUAGE_UNAVAILABLE = "LANGUAGE_UNAVAILABLE"
    UPSTREAM_BLOCKED = "UPSTREAM_BLOCKED"
    UPSTREAM_ERROR = "UPSTREAM_ERROR"
    RATE_LIMITED = "RATE_LIMITED"
    TIMEOUT = "TIMEOUT"
    INCOMPLETE = "INCOMPLETE"


class TrackKind(StrEnum):
    MANUAL = "MANUAL"
    GENERATED = "GENERATED"


@dataclass(frozen=True)
class TranscriptRequest:
    transcript_id: str
    video_id: str
    language: str
    translate_to: str | None
    prefer_hosted: bool = False
    """The requester cannot hear the video itself, so the hosted caption service goes first."""
    event_id: str = ""
    attempt: int = 1
    """With ``event_id``, names one paid call, so a repeated reservation counts once."""
    request_attempt: int = 1
    """The backend's count of requests for this transcript, echoed with the result so that an
    answer to an earlier request is refused."""


@dataclass(frozen=True)
class Segment:
    start_ms: int
    end_ms: int
    text: str

    def to_body(self) -> JsonObject:
        return {"startMs": self.start_ms, "endMs": self.end_ms, "text": self.text}


@dataclass(frozen=True)
class VideoInfo:
    title: str
    channel_name: str


@dataclass(frozen=True)
class StageSeconds:
    """Where the time of one fetch went, for the log."""

    fetch: float
    punctuation: float
    joining: float


@dataclass(frozen=True)
class Captions:
    kind: TrackKind
    source_language: str
    segments: tuple[Segment, ...]
    translation: tuple[Segment, ...] | None
    source: str | None = None
    """The backend's name of the caption source that delivered."""
    kind_is_known: bool = True
    """False when the source does not say whether a track is automatic; ``kind`` is then only what
    the backend is told."""
    timings: StageSeconds | None = field(default=None, compare=False)


@dataclass(frozen=True)
class TranscriptResult:
    outcome: Outcome
    failure_code: FailureCode | None = None
    video: VideoInfo | None = None
    captions: Captions | None = None
    available_languages: tuple[str, ...] = ()
    sources_changed_at: datetime | None = None
    """For a failure, ``changedAt`` of the caption policy the fetch followed."""

    @classmethod
    def failed(
        cls,
        code: FailureCode,
        available_languages: tuple[str, ...] = (),
        sources_changed_at: datetime | None = None,
    ) -> Self:
        return cls(
            Outcome.FAILED,
            failure_code=code,
            available_languages=available_languages,
            sources_changed_at=sources_changed_at,
        )

    def to_body(self) -> JsonObject:
        body: JsonObject = {"outcome": self.outcome.value}
        if self.failure_code is not None:
            body["failureCode"] = self.failure_code.value
        if self.available_languages:
            body["availableLanguages"] = list(self.available_languages)
        if self.sources_changed_at is not None:
            body["sourcesChangedAt"] = self.sources_changed_at.isoformat()
        if self.video is not None:
            body["video"] = {"title": self.video.title, "channelName": self.video.channel_name}
        if self.captions is not None:
            body["track"] = {
                "kind": self.captions.kind.value,
                "sourceLanguage": self.captions.source_language,
                "kindKnown": self.captions.kind_is_known,
            }
            if self.captions.source is not None:
                body["source"] = self.captions.source
            body["segments"] = _segments(self.captions.segments)
            if self.captions.translation is not None:
                body["translation"] = _segments(self.captions.translation)
        return body


def _segments(items: tuple[Segment, ...]) -> JsonValue:
    return [item.to_body() for item in items]
