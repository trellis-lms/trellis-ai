"""Reads Simplified Chinese captions, one piece per character."""

from collections.abc import Sequence

from trellis_transcript_readings.chinese import rules, syllables
from trellis_transcript_readings.chinese.lookup import look_up
from trellis_transcript_readings.chinese.risk import risky
from trellis_transcript_readings.chinese.script import is_mostly_traditional
from trellis_transcript_readings.engine import UnsupportedScriptError
from trellis_transcript_readings.model import Line
from trellis_transcript_readings.pieces import Span, build_line


class SimplifiedChineseEngine:
    def __init__(self) -> None:
        self._risky = risky()

    def syllables(self, text: str) -> list[tuple[str | None, bool]]:
        """Per character: pinyin with a tone digit (None when unread), and whether it is doubtful."""
        found = look_up(text)
        settled = rules.settled(text, found)
        doubtful = rules.doubtful(text)
        out: list[tuple[str | None, bool]] = []
        for at, (char, syllable) in enumerate(zip(text, found.syllables, strict=True)):
            if syllable is None:
                out.append((None, False))
            elif at in settled:
                out.append((settled[at], False))
            else:
                risk = (char, found.in_phrase[at]) in self._risky
                out.append((syllable, risk or at in doubtful))
        return out

    def read_line(self, text: str) -> Line:
        spans: list[Span] = []
        for at, (syllable, uncertain) in enumerate(self.syllables(text)):
            reading = None if syllable is None else syllables.write(syllable)
            if reading is not None:
                spans.append(Span(at, at + 1, reading, uncertain))
        return build_line(text, spans)

    def read(self, texts: Sequence[str]) -> tuple[Line, ...]:
        if is_mostly_traditional(texts):
            raise UnsupportedScriptError("the transcript is mostly Traditional Chinese")
        return tuple(self.read_line(text) for text in texts)
