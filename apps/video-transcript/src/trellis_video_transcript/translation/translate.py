"""Translates a whole transcript in batches, keeping the timeline one line for one segment."""

from collections.abc import Sequence
from dataclasses import replace

from trellis_core.logs import get_logger
from trellis_video_transcript.constants import MAX_SEGMENT_TEXT_CHARS, MAX_TOTAL_TEXT_CHARS
from trellis_video_transcript.translation.constants import (
    CONTEXT_LINES,
    EXTRA_CALLS_PER_JOB,
    MAX_SPLIT_DEPTH,
)
from trellis_video_transcript.translation.errors import TranslationRefusedError
from trellis_video_transcript.translation.model import (
    TimedLine,
    TranslatedBatch,
    TranslatedTranscript,
    TranslationFailureCode,
    WordMeaning,
)
from trellis_video_transcript.translation.progress import Batches
from trellis_video_transcript.translation.provider import Translator

_log = get_logger(__name__)


def translate_lines(
    translator: Translator,
    lines: Sequence[TimedLine],
    *,
    source_language: str,
    target_language: str,
    batch_size: int,
    done: Batches | None = None,
) -> TranslatedTranscript:
    """``done`` holds the batches an earlier attempt translated; new ones are added to it."""
    texts = [line.text for line in lines]
    translated: list[str] = []
    words: dict[str, WordMeaning] = {}
    done = {} if done is None else done
    starts = range(0, len(texts), batch_size)
    bounded = _Budget(translator, 2 * len(starts) + EXTRA_CALLS_PER_JOB)
    for start in starts:
        batch = texts[start : start + batch_size]
        context = texts[max(0, start - CONTEXT_LINES) : start]
        answer = done.get(start)
        if answer is None or len(answer.texts) != len(batch):
            answer = _translate_batch(bounded, batch, context, source_language, target_language, 0)
            done[start] = answer
        translated.extend(answer.texts)
        for word in answer.words:
            # The first occurrence wins: it is where the learner meets the word.
            words.setdefault(word.word.lower(), replace(word, line_index=start + word.line_index))
    out = tuple(
        TimedLine(line.start_ms, line.end_ms, text[:MAX_SEGMENT_TEXT_CHARS])
        for line, text in zip(lines, translated, strict=True)
    )
    if sum(len(line.text) for line in out) > MAX_TOTAL_TEXT_CHARS:
        raise TranslationRefusedError(
            TranslationFailureCode.OUTPUT_INVALID, "translation exceeds the backend's size limit"
        )
    return TranslatedTranscript(out, tuple(words.values()))


class _Budget:
    """Stops a job that asks a provider far more often than its transcript needs."""

    def __init__(self, translator: Translator, calls: int) -> None:
        self._translator = translator
        self._calls = calls

    def translate(
        self,
        lines: Sequence[str],
        *,
        context: Sequence[str],
        source_language: str,
        target_language: str,
    ) -> TranslatedBatch:
        if not self._calls:
            raise TranslationRefusedError(
                TranslationFailureCode.OUTPUT_INVALID, "too many answers did not match their lines"
            )
        self._calls -= 1
        return self._translator.translate(
            lines,
            context=context,
            source_language=source_language,
            target_language=target_language,
        )

    def close(self) -> None:
        self._translator.close()


def _translate_batch(
    translator: Translator,
    batch: Sequence[str],
    context: Sequence[str],
    source_language: str,
    target_language: str,
    depth: int,
) -> TranslatedBatch:
    try:
        return translator.translate(
            batch, context=context, source_language=source_language, target_language=target_language
        )
    except ValueError as mismatch:
        # A model sometimes merges two short lines; smaller batches almost always come back whole.
        if depth >= MAX_SPLIT_DEPTH or len(batch) == 1:
            raise TranslationRefusedError(
                TranslationFailureCode.OUTPUT_INVALID, str(mismatch)
            ) from mismatch
        _log.warning("translation batch did not match its lines, splitting", size=len(batch))
        middle = len(batch) // 2
        head = _translate_batch(
            translator, batch[:middle], context, source_language, target_language, depth + 1
        )
        tail_context = [*context, *batch[:middle]][-CONTEXT_LINES:]
        tail = _translate_batch(
            translator, batch[middle:], tail_context, source_language, target_language, depth + 1
        )
        return TranslatedBatch(
            head.texts + tail.texts,
            head.words
            + tuple(replace(word, line_index=middle + word.line_index) for word in tail.words),
        )
