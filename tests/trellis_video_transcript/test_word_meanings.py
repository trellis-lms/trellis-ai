"""Word meanings asked for with a translation: the prompt, what is kept, and what is reported."""

import asyncio
from collections.abc import Iterator, Sequence
from typing import cast

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from trellis_core.json_types import JsonObject, JsonValue
from trellis_sdk.generated.models.video_transcript import RecordTranslationResultRequest
from trellis_sdk.generated.resources.video_transcript import VideoTranscriptResource
from trellis_video_transcript.translation.constants import MAX_MEANING_CHARS, LlmProvider
from trellis_video_transcript.translation.llm import LlmModel, PydanticAiTranslator
from trellis_video_transcript.translation.model import (
    TimedLine,
    TranslatedBatch,
    TranslationOutcome,
    TranslationResult,
    WordMeaning,
)
from trellis_video_transcript.translation.prompt import (
    SYSTEM_PROMPT,
    WORDS_SYSTEM_PROMPT,
    build_prompt,
)
from trellis_video_transcript.translation.sink import SdkTranslationSink
from trellis_video_transcript.translation.translate import translate_lines

_LINES = ("The harbour was quiet.", "We set sail at dawn.")


@pytest.fixture(autouse=True)
def _event_loop() -> Iterator[None]:
    # The translator's run_sync expects the thread's loop; asking for a missing one only warns,
    # and warnings are errors here.
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield
    asyncio.set_event_loop(None)
    loop.close()


def _word(word: str, line: int, meaning: str = "gloss") -> JsonObject:
    return {"word": word, "meaning": meaning, "line": line}


def _translate(words: list[JsonValue], *, word_meanings: bool = True) -> TranslatedBatch:
    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        translations: list[JsonValue] = [{"index": i, "text": "t"} for i in range(len(_LINES))]
        args = {"translations": translations, "words": words}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, args)])

    translator = PydanticAiTranslator(
        LlmProvider.GEMINI,
        # A scripted model stands in for the vendors' classes; no request leaves the process.
        cast("LlmModel", FunctionModel(answer)),
        max_output_tokens=1000,
        timeout_s=1,
        word_meanings=word_meanings,
    )
    return translator.translate(_LINES, context=(), source_language="en", target_language="vi")


def test_prompt_asks_for_words_only_when_a_limit_is_given() -> None:
    assert "Words to pick: at most 6" in build_prompt(_LINES, (), "en", "vi", word_limit=6)
    assert "Words to pick" not in build_prompt(_LINES, (), "en", "vi")
    assert WORDS_SYSTEM_PROMPT.startswith(SYSTEM_PROMPT)
    assert "intermediate learner" in WORDS_SYSTEM_PROMPT


@pytest.mark.parametrize(
    "bad",
    [
        _word("harbour", 2),
        _word("harbour", -1),
        _word("dawn", 0),
        _word(" ", 0),
        _word("harbour", 0, " "),
        _word("harbour", 0, "x" * (MAX_MEANING_CHARS + 1)),
        {"word": "harbour", "meaning": "gloss", "line": "first"},
        {"word": "harbour"},
    ],
)
def test_an_invalid_word_is_dropped_without_failing_the_batch(bad: JsonObject) -> None:
    batch = _translate([bad])
    assert batch.words == ()
    assert len(batch.texts) == len(_LINES)


def test_a_word_matches_its_line_whatever_the_case() -> None:
    batch = _translate([_word("Harbour", 0, "x" * MAX_MEANING_CHARS)])
    assert [word.word for word in batch.words] == ["Harbour"]


def test_no_more_words_than_asked_for_are_kept() -> None:
    # Two lines ask for one word.
    assert len(_translate([_word("harbour", 0), _word("dawn", 1)]).words) == 1


def test_words_are_ignored_when_word_meanings_are_off() -> None:
    assert _translate([_word("harbour", 0)], word_meanings=False).words == ()


class _WordsTranslator:
    """Answers every batch with the same words, at line indexes of that batch."""

    def __init__(self, *words: WordMeaning, fail_above: int | None = None) -> None:
        self.words = words
        self.fail_above = fail_above

    def translate(
        self,
        lines: Sequence[str],
        *,
        context: Sequence[str],
        source_language: str,
        target_language: str,
    ) -> TranslatedBatch:
        if self.fail_above is not None and len(lines) > self.fail_above:
            raise ValueError("lines merged")
        return TranslatedBatch(
            tuple(lines), tuple(word for word in self.words if word.line_index < len(lines))
        )

    def close(self) -> None:
        pass


def _timed(count: int) -> list[TimedLine]:
    return [TimedLine(i, i + 1, f"line {i}") for i in range(count)]


def test_word_indexes_count_from_the_start_of_the_transcript_and_repeats_are_dropped() -> None:
    class _PerBatch(_WordsTranslator):
        def translate(
            self,
            lines: Sequence[str],
            *,
            context: Sequence[str],
            source_language: str,
            target_language: str,
        ) -> TranslatedBatch:
            first = lines[0].split()[-1]
            words = (WordMeaning("Line", "first", 0), WordMeaning(f"w{first}", "own", 1))
            return TranslatedBatch(tuple(lines), words)

    translated = translate_lines(
        _PerBatch(), _timed(4), source_language="en", target_language="vi", batch_size=2
    )
    assert [(w.word, w.line_index) for w in translated.words] == [
        ("Line", 0),
        ("w0", 1),
        ("w2", 3),
    ]


def test_word_indexes_survive_a_split_batch() -> None:
    translated = translate_lines(
        _WordsTranslator(WordMeaning("line", "gloss", 1), fail_above=2),
        _timed(4),
        source_language="en",
        target_language="vi",
        batch_size=4,
    )
    assert translated.words == (WordMeaning("line", "gloss", 1),)

    class _ByText(_WordsTranslator):
        def translate(
            self,
            lines: Sequence[str],
            *,
            context: Sequence[str],
            source_language: str,
            target_language: str,
        ) -> TranslatedBatch:
            if len(lines) > 2:
                raise ValueError("lines merged")
            return TranslatedBatch(tuple(lines), (WordMeaning(lines[1], "gloss", 1),))

    split = translate_lines(
        _ByText(), _timed(4), source_language="en", target_language="vi", batch_size=4
    )
    assert [w.line_index for w in split.words] == [1, 3]


class _Resource(VideoTranscriptResource):
    def __init__(self) -> None:
        self.sent: list[JsonObject] = []

    def record_translation_result(  # type: ignore[override]  # the answer is not read
        self, id: str, language: str, body: RecordTranslationResultRequest
    ) -> None:
        self.sent.append(body.model_dump(mode="json", by_alias=True, exclude_none=True))


def _sent(*, include_words: bool) -> JsonObject:
    resource = _Resource()
    result = TranslationResult(
        TranslationOutcome.READY,
        lines=(TimedLine(0, 1, "t"),),
        words=(WordMeaning("harbour", "gloss", 0),),
        include_words=include_words,
    )
    SdkTranslationSink(resource).send("1", "vi", result)
    return resource.sent[0]


def test_the_body_is_unchanged_while_word_meanings_are_off() -> None:
    assert _sent(include_words=False) == {
        "outcome": "READY",
        "segments": [{"startMs": 0, "endMs": 1, "text": "t"}],
    }


def test_the_body_carries_words_when_word_meanings_are_on() -> None:
    assert _sent(include_words=True)["words"] == [
        {"word": "harbour", "meaning": "gloss", "lineIndex": 0}
    ]
