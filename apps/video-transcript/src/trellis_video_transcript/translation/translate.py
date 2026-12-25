"""Translates a whole transcript in batches, keeping the timeline one line for one segment."""

from collections.abc import Sequence
from dataclasses import replace

from trellis_core.logs import get_logger
from trellis_video_transcript.constants import MAX_SEGMENT_TEXT_CHARS, MAX_TOTAL_TEXT_CHARS
from trellis_video_transcript.translation.constants import CONTEXT_LINES, MAX_SPLIT_DEPTH
from trellis_video_transcript.translation.errors import TranslationRefusedError
from trellis_video_transcript.translation.model import (
    TimedLine,
    TranslatedBatch,
    TranslatedTranscript,
    TranslationFailureCode,
    WordMeaning,
)
from trellis_video_transcript.translation.provider import Translator

_log = get_logger(__name__)


def translate_lines(
    translator: Translator,
    lines: Sequence[TimedLine],
    *,
    source_language: str,
    target_language: str,
    batch_size: int,
) -> TranslatedTranscript:
    texts = [line.text for line in lines]
    translated: list[str] = []
    words: dict[str, WordMeaning] = {}
    for start in range(0, len(texts), batch_size):
        batch = texts[start : start + batch_size]
        context = texts[max(0, start - CONTEXT_LINES) : start]
        answer = _translate_batch(translator, batch, context, source_language, target_language, 0)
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
