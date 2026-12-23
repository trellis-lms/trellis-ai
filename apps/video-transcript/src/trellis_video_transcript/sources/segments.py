"""Shared helpers of the caption sources: language matching and the limits every transcript must pass."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from trellis_video_transcript.constants import (
    MAX_SEGMENT_TEXT_CHARS,
    MAX_TIMELINE_MS,
    MAX_TOTAL_TEXT_CHARS,
    MS_PER_SECOND,
)
from trellis_video_transcript.model import Segment


class CaptionSnippet(Protocol):
    """One caption line, timed in seconds; what every caption source hands to :func:`bound_segments`."""

    @property
    def text(self) -> str: ...

    @property
    def start(self) -> float: ...

    @property
    def duration(self) -> float: ...


@dataclass(frozen=True)
class TimedText:
    """A caption line already in the seconds-based shape :func:`bound_segments` reads."""

    text: str
    start: float
    duration: float


def base_language(code: str) -> str:
    return code.lower().split("-")[0]


@dataclass(frozen=True)
class BoundedSegments:
    kept: tuple[Segment, ...]
    cut: bool
    """True when segments or text were dropped or shortened to fit the limits."""


def bound_segments(snippets: Iterable[CaptionSnippet], max_segments: int) -> BoundedSegments:
    """Segments that always pass the backend validator: ordered, 0 <= start < end <= 24 h, text of
    1 to 1000 characters, at most ``max_segments`` and 1,000,000 characters in total."""
    items: list[Segment] = []
    cut = False
    for snippet in snippets:
        text = " ".join(snippet.text.split())
        if len(text) > MAX_SEGMENT_TEXT_CHARS:
            text = text[:MAX_SEGMENT_TEXT_CHARS].rstrip()
            cut = True
        start_ms = max(0, round(snippet.start * MS_PER_SECOND))
        if not text or start_ms >= MAX_TIMELINE_MS:
            cut = cut or bool(text)
            continue
        end_ms = min(
            MAX_TIMELINE_MS,
            max(start_ms + 1, round((snippet.start + snippet.duration) * MS_PER_SECOND)),
        )
        items.append(Segment(start_ms, end_ms, text))
    # Overlapping automatic captions are not always delivered in start order.
    items.sort(key=lambda item: item.start_ms)
    kept: list[Segment] = []
    total = 0
    for item in items:
        if len(kept) >= max_segments or total + len(item.text) > MAX_TOTAL_TEXT_CHARS:
            cut = True
            break
        kept.append(item)
        total += len(item.text)
    return BoundedSegments(tuple(kept), cut)
