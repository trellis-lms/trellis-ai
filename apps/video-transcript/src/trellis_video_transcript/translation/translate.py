"""Translates a whole transcript in batches, keeping the timeline one line for one segment."""

import threading
from collections import deque
from collections.abc import Callable, MutableMapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextvars import copy_context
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
from trellis_video_transcript.translation.provider import Translator

_log = get_logger(__name__)


def translate_lines(
    translator: Translator,
    lines: Sequence[TimedLine],
    *,
    source_language: str,
    target_language: str,
    batch_size: int,
    done: MutableMapping[int, TranslatedBatch] | None = None,
    concurrency: int = 1,
    throttled: Callable[[], bool] = lambda: False,
) -> TranslatedTranscript:
    """``done`` holds the batches an earlier try translated; new ones are added to it as they come.
    Up to ``concurrency`` batches are translated at once, one while ``throttled``."""
    texts = [line.text for line in lines]
    done = {} if done is None else done
    starts = range(0, len(texts), batch_size)
    bounded = _Budget(translator, 2 * len(starts) + EXTRA_CALLS_PER_JOB)

    def batch_at(start: int) -> list[str]:
        return texts[start : start + batch_size]

    def translate_at(start: int) -> TranslatedBatch:
        context = texts[max(0, start - CONTEXT_LINES) : start]
        return _translate_batch(
            bounded, batch_at(start), context, source_language, target_language, 0
        )

    pending = deque(
        start
        for start in starts
        if (kept := done.get(start)) is None or len(kept.texts) != len(batch_at(start))
    )
    running: dict[Future[TranslatedBatch], int] = {}
    failure: BaseException | None = None
    with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="translate") as pool:
        while running or (pending and failure is None):
            width = 1 if throttled() else concurrency
            while pending and failure is None and len(running) < width:
                start = pending.popleft()
                running[pool.submit(copy_context().run, translate_at, start)] = start
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in finished:
                start = running.pop(future)
                # What the other batches in flight bring is kept even when one fails.
                if (error := future.exception()) is None:
                    done[start] = future.result()
                else:
                    failure = failure or error
    if failure is not None:
        raise failure

    translated: list[str] = []
    words: dict[str, WordMeaning] = {}
    for start in starts:
        answer = done[start]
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
        self._lock = threading.Lock()

    def translate(
        self,
        lines: Sequence[str],
        *,
        context: Sequence[str],
        source_language: str,
        target_language: str,
    ) -> TranslatedBatch:
        with self._lock:
            if not self._calls:
                raise TranslationRefusedError(
                    TranslationFailureCode.OUTPUT_INVALID,
                    "too many answers did not match their lines",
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
