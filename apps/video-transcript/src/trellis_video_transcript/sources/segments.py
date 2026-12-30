"""Shared helpers of the caption sources: language matching and the limits every transcript must pass."""

import itertools
import re
import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from trellis_video_transcript.constants import (
    FULL_WIDTH_END_MARKS,
    JOIN_ESTIMATED_PAUSE_MS,
    JOIN_MAX_DURATION_MS,
    JOIN_MAX_DURATION_MS_PUNCTUATED,
    JOIN_MAX_UNSPACED_CHARS,
    JOIN_MAX_UNSPACED_CHARS_PUNCTUATED,
    JOIN_MAX_WORDS,
    JOIN_MAX_WORDS_PUNCTUATED,
    JOIN_MIN_SEGMENT_MS,
    JOIN_PAUSE_MS,
    MAX_SEGMENT_TEXT_CHARS,
    MAX_SEGMENTS_LIMIT,
    MAX_TIMELINE_MS,
    MAX_TOTAL_TEXT_CHARS,
    MS_PER_SECOND,
    PUNCTUATED_UNSPACED_CHARS_PER_END,
    PUNCTUATED_WORDS_PER_END,
    SENTENCE_CLOSERS,
    SENTENCE_END_MARKS,
    UNSPACED_LANGUAGES,
)
from trellis_video_transcript.model import Segment

# The tags the backend accepts, and the ISO 639-2 codes that name no one language.
_LANGUAGE_TAG: Final = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$")
_NO_LANGUAGE: Final = frozenset({"mis", "mul", "und", "zxx"})
_CLOSERS: Final = f"[{re.escape(SENTENCE_CLOSERS)}]*"
_ENDS_SENTENCE: Final = re.compile(f"[{re.escape(SENTENCE_END_MARKS)}]{_CLOSERS}$")
# One match per sentence end anywhere in a line, not only at its end.
_SENTENCE_END: Final = re.compile(
    f"[{FULL_WIDTH_END_MARKS}]+|[{re.escape(SENTENCE_END_MARKS)}]+(?={_CLOSERS}(?:\\s|$))"
)
# The same ends with more of the line to come, up to where the next sentence starts.
_INNER_SENTENCE_END: Final = re.compile(
    f"(?:[{FULL_WIDTH_END_MARKS}]+{_CLOSERS}|[{re.escape(SENTENCE_END_MARKS)}]+{_CLOSERS}(?=\\s))"
    "\\s*"
)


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


def names_a_language(code: str) -> bool:
    """Whether captions tagged ``code`` can be delivered as captions of that language."""
    return bool(_LANGUAGE_TAG.match(code)) and base_language(code) not in _NO_LANGUAGE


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


def split_at_sentence_ends(segments: Sequence[Segment]) -> tuple[Segment, ...]:
    """Cuts a line where a sentence ends inside it, which in automatic tracks is where most
    sentences end. The times inside a line are unknown, so they are shared by character count over
    the time until the line or the next one ends it."""
    parts: list[Segment] = []
    for index, line in enumerate(segments):
        cuts = [
            match.end()
            for match in _INNER_SENTENCE_END.finditer(line.text)
            if match.end() < len(line.text)
        ]
        span = _spoken_end_ms(segments, index) - line.start_ms
        # Under a millisecond per character, two parts could start at the same time.
        if not cuts or span < len(line.text):
            parts.append(line)
            continue
        offsets = [0, *cuts, len(line.text)]
        starts = [line.start_ms + span * offset // len(line.text) for offset in offsets[:-1]]
        ends = [*starts[1:], line.end_ms]
        parts.extend(
            Segment(start_ms, end_ms, line.text[first:last].rstrip())
            for start_ms, end_ms, first, last in zip(
                starts, ends, offsets[:-1], offsets[1:], strict=True
            )
        )
    return tuple(parts)


def join_sentences(segments: Sequence[Segment], language: str) -> tuple[tuple[int, int], ...]:
    """Which caption lines make one sentence: ``(start, end exclusive)`` index pairs that cover
    ``segments`` in order. ``segments`` must be in start order, as :func:`bound_segments` returns."""
    if not segments:
        return ()
    unspaced = base_language(language) in UNSPACED_LANGUAGES
    punctuated = is_punctuated(segments, unspaced)
    if unspaced:
        max_units = JOIN_MAX_UNSPACED_CHARS_PUNCTUATED if punctuated else JOIN_MAX_UNSPACED_CHARS
    else:
        max_units = JOIN_MAX_WORDS_PUNCTUATED if punctuated else JOIN_MAX_WORDS
    max_duration_ms = JOIN_MAX_DURATION_MS_PUNCTUATED if punctuated else JOIN_MAX_DURATION_MS

    pace_ms = None if punctuated else _median_pace_ms(segments, unspaced)

    groups: list[tuple[int, int]] = []
    start = 0
    units = _units(segments[0].text, unspaced)
    chars = len(segments[0].text)
    separator_chars = len(_separator(unspaced))
    for index in range(1, len(segments)):
        previous, line = segments[index - 1], segments[index]
        line_units = _units(line.text, unspaced)
        joined_chars = chars + separator_chars + len(line.text)
        if (
            _ENDS_SENTENCE.search(previous.text)
            or _paused(previous, line, pace_ms, unspaced)
            or units + line_units > max_units
            or _spoken_end_ms(segments, index) - segments[start].start_ms > max_duration_ms
            or joined_chars > MAX_SEGMENT_TEXT_CHARS
        ):
            groups.append((start, index))
            start, units, chars = index, line_units, len(line.text)
        else:
            units, chars = units + line_units, joined_chars
    groups.append((start, len(segments)))
    return tuple(groups)


def apply_groups(
    segments: Sequence[Segment], groups: Sequence[tuple[int, int]], language: str
) -> tuple[Segment, ...]:
    """One segment per group, within the same limits as :func:`bound_segments`. Added spaces,
    split lines or a translation longer than its source can pass them, so text is cut and trailing
    segments are dropped where needed."""
    separator = _separator(base_language(language) in UNSPACED_LANGUAGES)
    joined: list[Segment] = []
    total = 0
    for index, (start, end) in enumerate(groups):
        text = separator.join(line.text for line in segments[start:end])
        text = text[:MAX_SEGMENT_TEXT_CHARS].rstrip()
        total += len(text)
        if len(joined) >= MAX_SEGMENTS_LIMIT or total > MAX_TOTAL_TEXT_CHARS:
            break
        start_ms, end_ms = segments[start].start_ms, segments[end - 1].end_ms
        if index + 1 < len(groups):
            floor_ms = min(end_ms, start_ms + JOIN_MIN_SEGMENT_MS)
            end_ms = max(floor_ms, min(end_ms, segments[groups[index + 1][0]].start_ms))
        joined.append(Segment(start_ms, end_ms, text))
    return tuple(joined)


def _spoken_end_ms(segments: Sequence[Segment], index: int) -> int:
    """A line's end, or the next line's start where that comes first: what is left of an automatic
    line after that is only time on screen."""
    end_ms = segments[index].end_ms
    if index + 1 < len(segments):
        return min(end_ms, segments[index + 1].start_ms)
    return end_ms


def _median_pace_ms(segments: Sequence[Segment], unspaced: bool) -> float:
    """Milliseconds from one line's start to the next, per word or character of the first."""
    paces = [
        (following.start_ms - line.start_ms) / _units(line.text, unspaced)
        for line, following in itertools.pairwise(segments)
    ]
    return statistics.median(paces) if paces else 0.0


def _paused(previous: Segment, line: Segment, pace_ms: float | None, unspaced: bool) -> bool:
    """``pace_ms`` is given where the pause may be estimated for overlapping lines."""
    if pace_ms is None or previous.end_ms <= line.start_ms:
        return line.start_ms - previous.end_ms >= JOIN_PAUSE_MS
    spoken_ms = _units(previous.text, unspaced) * pace_ms
    return line.start_ms - previous.start_ms - spoken_ms >= JOIN_ESTIMATED_PAUSE_MS


def _separator(unspaced: bool) -> str:
    return "" if unspaced else " "


def _units(text: str, unspaced: bool) -> int:
    """The length a forced cut and the punctuation test count in: characters or words."""
    return len(text) if unspaced else len(text.split())


def is_punctuated(segments: Sequence[Segment], unspaced: bool) -> bool:
    """Decided once per track: a stray mark in an automatic track must not widen the limits."""
    ends = sum(len(_SENTENCE_END.findall(line.text)) for line in segments)
    units = sum(_units(line.text, unspaced) for line in segments)
    per_end = PUNCTUATED_UNSPACED_CHARS_PER_END if unspaced else PUNCTUATED_WORDS_PER_END
    return ends * per_end >= units
