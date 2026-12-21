"""What every caption source shares: its name and the contract the router relies on."""

from enum import StrEnum
from typing import Protocol

from trellis_video_transcript.model import Captions, TranscriptRequest


class SourceName(StrEnum):
    YOUTUBE = "youtube"
    SUPADATA = "supadata"
    DAMI = "dami"


class CaptionSource(Protocol):
    def fetch(self, request: TranscriptRequest) -> Captions:
        """Raises :class:`CaptionsRefusedError` (settled for this source) or
        :class:`SourceUnavailableError` (cannot answer now; the router asks the next source)."""
        ...

    def close(self) -> None: ...
