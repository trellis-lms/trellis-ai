"""A long translation through providers that fail now and then, hang or limit: what is done stays."""

import json
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast

import pytest
from pydantic import SecretStr

from trellis_video_transcript.translation import llm
from trellis_video_transcript.translation.constants import LlmProvider
from trellis_video_transcript.translation.deadline import Deadline
from trellis_video_transcript.translation.errors import (
    ProviderQuotaError,
    ProviderUnavailableError,
    TranslationRefusedError,
)
from trellis_video_transcript.translation.llm import (
    FailoverTranslator,
    PydanticAiTranslator,
    build_model,
)
from trellis_video_transcript.translation.model import (
    TimedLine,
    TranslatedBatch,
    TranslationJob,
    WordMeaning,
)
from trellis_video_transcript.translation.pool import ProviderPool
from trellis_video_transcript.translation.progress import Progress
from trellis_video_transcript.translation.translate import translate_lines

_LINES = tuple(TimedLine(index * 1000, (index + 1) * 1000, f"line {index}") for index in range(22))
_JOB = TranslationJob(transcript_id="7", source_language="en", target_language="vi")


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class _Faulty:
    """Raises what ``fault`` says for its nth call (from 1), else translates."""

    model_name = "faulty"

    def __init__(
        self,
        provider: LlmProvider,
        fault: Callable[[int], Exception | None] = lambda _: None,
        *,
        clock: _Clock | None = None,
        takes_s: float = 0,
    ) -> None:
        self.provider = provider
        self.batches: list[str] = []
        self.timeouts: list[float] = []
        self._fault = fault
        self._clock = clock
        self._takes_s = takes_s
        self._lock = threading.Lock()

    def translate(
        self,
        lines: Sequence[str],
        *,
        context: Sequence[str],
        source_language: str,
        target_language: str,
        timeout_s: float,
    ) -> TranslatedBatch:
        with self._lock:
            self.batches.append(lines[0])
            self.timeouts.append(timeout_s)
            number = len(self.batches)
        if self._clock is not None:
            self._clock.now += self._takes_s
        if (error := self._fault(number)) is not None:
            raise error
        return TranslatedBatch(tuple(f"vi {line}" for line in lines), ())


def _failover(*translators: _Faulty, clock: _Clock | None = None) -> FailoverTranslator:
    clock = clock or _Clock()
    return FailoverTranslator(
        cast("list[PydanticAiTranslator]", list(translators)), clock=clock, sleep=clock.sleep
    )


def _translate(translator: FailoverTranslator, **kwargs: object) -> list[str]:
    done = translate_lines(
        translator,
        _LINES,
        source_language="en",
        target_language="vi",
        batch_size=2,
        throttled=lambda: translator.throttled,
        **kwargs,  # type: ignore[arg-type]
    )
    return [line.text for line in done.lines]


def test_a_fault_repeats_only_its_own_batch() -> None:
    down = ProviderUnavailableError("503")
    flaky = _Faulty(LlmProvider.GEMINI, lambda call: down if call in {2, 5, 8, 9} else None)

    texts = _translate(_failover(flaky), concurrency=3)

    assert texts == [f"vi line {index}" for index in range(22)]
    assert len(flaky.batches) == 11 + 4


def test_a_batch_that_keeps_failing_goes_to_the_next_provider_and_the_first_stays() -> None:
    def fault(call: int) -> Exception | None:
        return ProviderUnavailableError("503") if call <= 6 else None

    clock = _Clock()
    first = _Faulty(LlmProvider.GEMINI, fault)
    second = _Faulty(LlmProvider.OPENAI, clock=clock, takes_s=10)

    _translate(_failover(first, second, clock=clock))

    # The next provider has the batch, and the rest of the minute; then the first is first again.
    assert second.batches == [f"line {index}" for index in range(0, 12, 2)]
    assert first.batches[6:] == [f"line {index}" for index in range(12, 22, 2)]


def test_after_a_limit_batches_go_one_at_a_time() -> None:
    limited = _Faulty(
        LlmProvider.GEMINI, lambda call: ProviderQuotaError("429") if call == 1 else None
    )
    translator = _failover(limited)

    _translate(translator, concurrency=3)

    assert translator.throttled


def test_no_answer_ends_the_job_and_leaves_time_for_the_next_provider() -> None:
    clock = _Clock()
    silent = ProviderUnavailableError("no answer in time")
    first = _Faulty(LlmProvider.GEMINI, lambda _: silent, clock=clock, takes_s=45)
    second = _Faulty(LlmProvider.OPENAI, lambda _: silent, clock=clock, takes_s=45)
    translator = _failover(first, second, clock=clock)
    translator.within(Deadline(stall_s=90, total_s=480, clock=clock))

    with pytest.raises(TranslationRefusedError):
        _translate(translator)

    assert (first.timeouts, second.timeouts) == ([45], [45])
    assert clock.now <= 100


def test_a_job_that_keeps_coming_ends_only_at_its_total_time() -> None:
    clock = _Clock()
    slow = _Faulty(LlmProvider.GEMINI, clock=clock, takes_s=60)
    translator = _failover(slow, clock=clock)
    translator.within(Deadline(stall_s=90, total_s=300, clock=clock))
    done: dict[int, TranslatedBatch] = {}

    with pytest.raises(TranslationRefusedError):
        _translate(translator, done=done)

    assert len(done) == 5


def test_finished_batches_survive_a_failed_job_and_a_restart(tmp_path: Path) -> None:
    down = ProviderUnavailableError("503")
    broken = _Faulty(LlmProvider.GEMINI, lambda call: down if call > 4 else None)
    before = Progress(tmp_path)
    with pytest.raises(TranslationRefusedError):
        _translate(_failover(broken), done=before.of(_JOB, "cut"))
    before.close()
    working = _Faulty(LlmProvider.GEMINI)
    after = Progress(tmp_path)

    texts = _translate(_failover(working), done=after.of(_JOB, "cut"))

    assert len(working.batches) == 11 - 4
    assert texts == [f"vi line {index}" for index in range(22)]
    assert after.of(_JOB, "another cut") == {}
    after.forget(_JOB)
    assert after.of(_JOB, "cut") == {}


def test_a_saved_batch_keeps_its_words() -> None:
    progress = Progress()
    batch = TranslatedBatch(("a",), (WordMeaning("harbour", "cảng", 0),))

    progress.of(_JOB, "cut")[0] = batch

    assert progress.of(_JOB, "cut") == {0: batch}


def test_a_provider_that_used_up_its_tries_is_asked_last_for_a_minute_by_every_job() -> None:
    clock = _Clock()
    pool = ProviderPool(clock=clock)
    down = _Faulty(LlmProvider.GEMINI, lambda _: ProviderUnavailableError("503"))
    working = _Faulty(LlmProvider.OPENAI)

    def job() -> FailoverTranslator:
        return FailoverTranslator(
            cast("list[PydanticAiTranslator]", [down, working]),
            pool=pool,
            clock=clock,
            sleep=lambda _: None,
        )

    _translate(job())
    after_first = len(down.batches)
    _translate(job())
    clock.now += 61
    _translate(job())

    assert after_first == 6
    assert len(down.batches) == 12


def test_two_jobs_at_once_the_one_with_a_hanging_provider_does_not_hold_up_the_other() -> None:
    release = threading.Event()

    class _Hanging(_Faulty):
        def translate(
            self,
            lines: Sequence[str],
            *,
            context: Sequence[str],
            source_language: str,
            target_language: str,
            timeout_s: float,
        ) -> TranslatedBatch:
            release.wait(10)
            raise ProviderUnavailableError("no answer in time")

    pool = ProviderPool()
    stuck = FailoverTranslator(
        cast("list[PydanticAiTranslator]", [_Hanging(LlmProvider.GEMINI)]),
        pool=pool,
        sleep=lambda _: None,
    )
    fine = FailoverTranslator(
        cast("list[PydanticAiTranslator]", [_Faulty(LlmProvider.GEMINI)]), pool=pool
    )
    failures: list[BaseException] = []

    def run_stuck() -> None:
        try:
            _translate(stuck, concurrency=3)
        except TranslationRefusedError as refused:
            failures.append(refused)

    first = threading.Thread(target=run_stuck)
    first.start()

    texts = _translate(fine, concurrency=3)
    still_running = first.is_alive()
    release.set()
    first.join(10)

    assert len(texts) == 22
    assert still_running
    assert len(failures) == 1


def test_calls_to_one_provider_are_bounded_over_all_jobs() -> None:
    lock = threading.Lock()
    running = [0, 0]

    class _Counting(_Faulty):
        def translate(
            self,
            lines: Sequence[str],
            *,
            context: Sequence[str],
            source_language: str,
            target_language: str,
            timeout_s: float,
        ) -> TranslatedBatch:
            with lock:
                running[0] += 1
                running[1] = max(running)
            time.sleep(0.01)
            with lock:
                running[0] -= 1
            return TranslatedBatch(tuple(lines), ())

    pool = ProviderPool(2)
    jobs = [
        threading.Thread(
            target=_translate,
            args=(
                FailoverTranslator(
                    cast("list[PydanticAiTranslator]", [_Counting(LlmProvider.GEMINI)]), pool=pool
                ),
            ),
            kwargs={"concurrency": 3},
        )
        for _ in range(3)
    ]
    for job in jobs:
        job.start()
    for job in jobs:
        job.join(10)

    assert running[1] == 2


class _Vendor(BaseHTTPRequestHandler):
    """An OpenAI look-alike; ``plan`` says what each request gets: ok, 503, 429 or hang."""

    plan: Callable[[int], str]
    calls: list[str]
    lock: threading.Lock

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_POST(self) -> None:
        sent = json.loads(self.rfile.read(int(self.headers["content-length"])))
        with self.lock:
            answer = type(self).plan(len(self.calls) + 1)
            self.calls.append(answer)
        if answer == "hang":
            time.sleep(1.5)
            return
        if answer != "ok":
            self.send_response(int(answer))
            self.send_header("Retry-After", "7")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
            return
        numbered = sent["messages"][-1]["content"].split("Lines:")[-1].strip().splitlines()
        content = {"translations": [{"index": i, "text": f"vi {i}"} for i in range(len(numbered))]}
        body = json.dumps(
            {
                "id": "c",
                "object": "chat.completion",
                "created": 0,
                "model": sent["model"],
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": json.dumps(content)},
                    }
                ],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def vendor(monkeypatch: pytest.MonkeyPatch) -> Iterator[type[_Vendor]]:
    class Handler(_Vendor):
        calls: list[str] = []
        lock = threading.Lock()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    yield Handler
    server.shutdown()
    server.server_close()


def _real(timeout_s: float) -> PydanticAiTranslator:
    model = build_model(LlmProvider.OPENAI, "gpt-6-luna", SecretStr("fake-key"), timeout_s)
    return PydanticAiTranslator(
        LlmProvider.OPENAI, model, max_output_tokens=500, timeout_s=timeout_s
    )


def test_a_vendor_that_answers_503_four_times_in_eleven_calls_still_translates(
    vendor: type[_Vendor],
) -> None:
    vendor.plan = lambda call: "503" if call in {3, 4, 7, 10} else "ok"
    waits: list[float] = []
    real = _real(5)
    translator = FailoverTranslator([real], sleep=waits.append)

    texts = _translate(translator, concurrency=3)

    assert len(texts) == 22
    assert vendor.calls.count("ok") == 11
    assert len(waits) == 4
    assert min(waits) >= 7  # Retry-After
    used = real.take_usage()
    assert (used.input_tokens, used.output_tokens) == (33, 22)


def test_a_vendors_429_asks_to_wait_as_long_as_it_says(vendor: type[_Vendor]) -> None:
    vendor.plan = lambda call: "429" if call == 1 else "ok"
    waits: list[float] = []
    translator = FailoverTranslator([_real(5)], sleep=waits.append)

    _translate(translator)

    assert waits == [7.0]
    assert translator.throttled


def test_a_call_that_hangs_is_ended_and_tried_again(
    vendor: type[_Vendor], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm, "MIN_CALL_TIMEOUT_S", 0.1)
    vendor.plan = lambda call: "hang" if call == 1 else "ok"
    translator = FailoverTranslator([_real(0.3)], call_timeout_s=0.3, sleep=lambda _: None)

    texts = _translate(translator)

    assert len(texts) == 22
    assert vendor.calls.count("ok") == 11


def test_a_lost_connection_to_gemini_is_a_fault_to_try_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://127.0.0.1:1")
    model = build_model(LlmProvider.GEMINI, "gemini-3.5-flash-lite", SecretStr("fake-key"), 12)
    translator = PydanticAiTranslator(
        LlmProvider.GEMINI, model, max_output_tokens=500, timeout_s=12
    )

    with pytest.raises(ProviderUnavailableError):
        translator.translate(
            ["a"], context=[], source_language="en", target_language="vi", timeout_s=12
        )
