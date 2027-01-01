"""What a translation may spend: failover, bounded calls, batches not paid twice, keys from the backend."""

from collections.abc import Sequence
from typing import cast

import pytest
from pydantic_ai.exceptions import ModelHTTPError

from trellis_sdk.generated.models.translation_provider import (
    ReportTranslationKeyAnsweredRequest,
    ReportTranslationKeyLimitedRequest,
    ReportTranslationKeyRefusedRequest,
    WorkerTranslationProviderView,
)
from trellis_sdk.generated.resources.translation_provider import TranslationProviderResource
from trellis_video_transcript.translation.config import VideoTranslationConfig
from trellis_video_transcript.translation.constants import LlmProvider
from trellis_video_transcript.translation.errors import (
    ProviderCapReachedError,
    ProviderLimit,
    ProviderQuotaError,
    ProviderRejectedError,
    ProviderUnavailableError,
    Rejection,
    TranslationRefusedError,
)
from trellis_video_transcript.translation.llm import (
    FailoverTranslator,
    PydanticAiTranslator,
    _classify,
)
from trellis_video_transcript.translation.model import (
    TimedLine,
    TranslatedBatch,
    TranslationFailureCode,
)
from trellis_video_transcript.translation.provider import ProviderTranslator
from trellis_video_transcript.translation.providers import BackendTranslators
from trellis_video_transcript.translation.translate import translate_lines

_TIMED = tuple(TimedLine(index * 1000, (index + 1) * 1000, f"line {index}") for index in range(4))


class _Scripted:
    model_name = "scripted"

    def __init__(self, provider: LlmProvider, *failures: Exception) -> None:
        self.provider = provider
        self.calls = 0
        self._failures = list(failures)

    def close(self) -> None:
        return

    def translate(
        self,
        lines: Sequence[str],
        *,
        context: Sequence[str],
        source_language: str,
        target_language: str,
        timeout_s: float | None = None,
    ) -> TranslatedBatch:
        self.calls += 1
        if self._failures:
            raise self._failures.pop(0)
        return TranslatedBatch(tuple(f"t {line}" for line in lines), ())


def _failover(*translators: _Scripted) -> FailoverTranslator:
    return FailoverTranslator(
        cast("list[PydanticAiTranslator]", list(translators)), sleep=lambda _: None
    )


def _run(translator: FailoverTranslator | _Scripted, **kwargs: object) -> None:
    translate_lines(
        translator,
        _TIMED,
        source_language="en",
        target_language="vi",
        batch_size=2,
        **kwargs,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, "", Rejection.KEY_REFUSED),
        (402, "", Rejection.NO_CREDIT),
        (404, "", Rejection.UNKNOWN_MODEL),
    ],
)
def test_what_asking_again_cannot_change_is_not_retried(
    status: int, body: str, expected: Rejection
) -> None:
    error = _classify(ModelHTTPError(status, "model", body))

    assert isinstance(error, ProviderRejectedError)
    assert error.rejection is expected


def test_a_refusing_provider_is_asked_once_in_a_job() -> None:
    refused = _Scripted(LlmProvider.GEMINI, ProviderRejectedError(Rejection.NO_CREDIT, "402"))
    working = _Scripted(LlmProvider.OPENAI)

    _run(_failover(refused, working))

    assert (refused.calls, working.calls) == (1, 2)


def test_a_reached_character_limit_moves_on_at_once_without_cooling_the_provider() -> None:
    capped = _Scripted(LlmProvider.GOOGLE_TRANSLATE, ProviderCapReachedError("limit"))
    working = _Scripted(LlmProvider.OPENAI)
    translator = _failover(capped, working)

    _run(translator)

    assert (capped.calls, working.calls) == (2, 1)


def test_refused_keys_everywhere_report_the_server_as_not_configured() -> None:
    refused = _Scripted(LlmProvider.GEMINI, ProviderRejectedError(Rejection.KEY_REFUSED, "401"))

    with pytest.raises(TranslationRefusedError) as raised:
        _run(_failover(refused))

    assert raised.value.code is TranslationFailureCode.NOT_CONFIGURED


def test_a_retry_does_not_pay_again_for_translated_batches() -> None:
    limit = ProviderQuotaError("429")
    done: dict[int, TranslatedBatch] = {0: TranslatedBatch(("a", "b"), ())}
    limited = _Scripted(LlmProvider.GEMINI, *[limit] * 6)

    with pytest.raises(TranslationRefusedError):
        _run(_failover(limited), done=done)
    _run(_failover(limited), done=done)

    assert limited.calls == 7
    assert sorted(done) == [0, 2]


def test_answers_that_never_match_stop_after_a_bounded_number_of_calls() -> None:
    translator = _Scripted(LlmProvider.GEMINI, *[ValueError("merged")] * 100)

    with pytest.raises(TranslationRefusedError) as raised:
        _run(translator)

    assert raised.value.code is TranslationFailureCode.OUTPUT_INVALID
    assert translator.calls <= 8


class _Resource:
    def __init__(self, *saved: WorkerTranslationProviderView) -> None:
        self.saved = list(saved)
        self.refused: list[ReportTranslationKeyRefusedRequest] = []
        self.limited: list[ReportTranslationKeyLimitedRequest] = []
        self.answered: list[ReportTranslationKeyAnsweredRequest] = []

    def read_translation_provider_keys(self) -> list[WorkerTranslationProviderView]:
        return self.saved

    def report_translation_key_refused(self, body: ReportTranslationKeyRefusedRequest) -> None:
        self.refused.append(body)

    def report_translation_key_limited(self, body: ReportTranslationKeyLimitedRequest) -> None:
        self.limited.append(body)

    def report_translation_key_answered(self, body: ReportTranslationKeyAnsweredRequest) -> None:
        self.answered.append(body)


def _backend(resource: _Resource) -> BackendTranslators:
    return BackendTranslators(
        cast("TranslationProviderResource", resource), VideoTranslationConfig()
    )


def test_without_a_saved_key_there_is_nothing_to_call() -> None:
    assert _backend(_Resource()).for_job() is None


def test_each_job_reads_the_keys_again() -> None:
    resource = _Resource()
    source = _backend(resource)
    assert source.for_job() is None

    resource.saved = [
        WorkerTranslationProviderView.model_validate(
            {
                "provider": "OPENAI",
                "model": "gpt-6-luna",
                "key": "test-key-0001",
                "revision": "3",
                "limited": False,
            }
        )
    ]

    assert source.for_job() is not None


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (429, ProviderLimit.RATE_LIMIT),
        (503, ProviderLimit.OVERLOADED),
        (529, ProviderLimit.OVERLOADED),
        (500, None),
    ],
)
def test_the_reason_a_provider_does_not_answer_is_read_from_the_status(
    status: int, expected: ProviderLimit | None
) -> None:
    error = _classify(ModelHTTPError(status, "model", ""))

    assert isinstance(error, ProviderUnavailableError)
    assert error.limit is expected


def _job_translators(
    resource: _Resource, *scripted: _Scripted, limited: bool = False
) -> FailoverTranslator:
    resource.saved = [
        WorkerTranslationProviderView.model_validate(
            {
                "provider": each.provider.name,
                "model": "m",
                "key": "test-key-0001",
                "revision": "3",
                "limited": limited,
            }
        )
        for each in scripted
    ]
    job = _backend(resource).for_job()
    assert isinstance(job, FailoverTranslator)
    # The providers are swapped for scripted ones; what is reported about them is the real code.
    job._translators = cast("list[ProviderTranslator]", list(scripted))
    job._sleep = lambda _: None
    return job


def test_each_reason_is_reported_once_and_an_answer_clears_it() -> None:
    resource = _Resource()
    busy = ProviderUnavailableError("503", limit=ProviderLimit.OVERLOADED)
    first = _Scripted(LlmProvider.GEMINI, busy, busy)

    _run(_job_translators(resource, first))

    assert [report.limit.value for report in resource.limited] == ["OVERLOADED"]
    assert [report.revision for report in resource.answered] == [3]


def test_no_credit_is_reported_and_the_next_provider_clears_only_itself() -> None:
    resource = _Resource()
    broke = _Scripted(LlmProvider.GEMINI, ProviderRejectedError(Rejection.NO_CREDIT, "402"))
    working = _Scripted(LlmProvider.OPENAI)

    _run(_job_translators(resource, broke, working))

    assert [(r.provider.value, r.limit.value) for r in resource.limited] == [
        ("GEMINI", "NO_CREDIT")
    ]
    assert resource.answered == []


def test_a_provider_limited_before_the_job_is_cleared_by_its_first_answer() -> None:
    resource = _Resource()

    _run(_job_translators(resource, _Scripted(LlmProvider.GEMINI), limited=True))

    assert len(resource.answered) == 1
