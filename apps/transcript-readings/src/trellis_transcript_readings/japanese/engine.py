"""Reads Japanese captions line by line; no rule needs the neighbouring lines."""

from collections.abc import Sequence

from trellis_transcript_readings.japanese import doubt, numbers, rules
from trellis_transcript_readings.japanese.kana import has_kanji, to_hiragana
from trellis_transcript_readings.japanese.okurigana import split
from trellis_transcript_readings.japanese.tokenizer import Tokenizer
from trellis_transcript_readings.japanese.word import Verdict, Word
from trellis_transcript_readings.model import Kana, Line
from trellis_transcript_readings.pieces import Span, build_line


def _merge_numbers(text: str, words: list[Word]) -> list[Word]:
    """Replaces a number and its counter by one word, when both sit on word boundaries."""
    starts = {word.start: index for index, word in enumerate(words)}
    ends = {word.end: index for index, word in enumerate(words)}
    merged: dict[int, tuple[int, Word]] = {}
    for match in numbers.COUNTED.finditer(text):
        first, last = starts.get(match.start()), ends.get(match.end())
        if first is None or last is None or last < first:
            continue
        written = match["number"]
        # One dictionary word in kanji (一人, 三日) is read by the dictionary.
        if not written[0].isdecimal() and first == last:
            continue
        value = numbers.number_value(written)
        if value is None:
            continue
        counted = numbers.read_counted(
            value, match["counter"], text[: match.start()], text[match.end() :]
        )
        if counted is None:
            continue
        reading = counted.reading + ("じゅう" if match["whole"] else "")
        verdict = Verdict.SETTLED if counted.sure else Verdict.DOUBTFUL
        word = Word(match.start(), match.end(), match[0], reading, words[first].pos, verdict)
        merged[first] = (last, word)
    out: list[Word] = []
    index = 0
    while index < len(words):
        last, word = merged.get(index, (index, words[index]))
        out.append(word)
        index = last + 1
    return out


class JapaneseEngine:
    def __init__(self) -> None:
        self._tokenizer = Tokenizer()

    def words(self, text: str) -> list[tuple[Word, bool]]:
        """The words of a line with their final reading, and whether it is doubtful."""
        words = _merge_numbers(text, self._tokenizer.words(text))
        rules.apply(text, words)
        return [
            (word, word.reading is not None and doubt.is_doubtful(word, previous, self._tokenizer))
            for previous, word in zip([None, *words], words, strict=False)
        ]

    def read_line(self, text: str) -> Line:
        spans: list[Span] = []
        for word, uncertain in self.words(text):
            reading = word.reading
            if reading is None:
                continue
            reading = to_hiragana(reading)
            if numbers.COUNTED.fullmatch(word.surface):
                # A number and its counter are one piece, digits included.
                spans.append(Span(word.start, word.end, Kana(reading), uncertain))
            elif has_kanji(word.surface):
                spans.extend(
                    Span(
                        word.start + ruby.start,
                        word.start + ruby.end,
                        Kana(ruby.reading),
                        uncertain,
                    )
                    for ruby in split(word.surface, reading)
                )
        return build_line(text, spans)

    def read(self, texts: Sequence[str]) -> tuple[Line, ...]:
        return tuple(self.read_line(text) for text in texts)
