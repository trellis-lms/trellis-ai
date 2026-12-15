"""Retry schedule and circuit breaker: a backend that sheds load must see fewer, spread-out calls."""

import httpx
import pytest

from trellis_core.backoff import Backoff
from trellis_sdk.breaker import BreakerState, CircuitBreaker, CircuitBreakerConfig
from trellis_sdk.errors import ApiError, CircuitOpenError
from trellis_sdk.http import HttpClientConfig, TrellisHttpClient

THRESHOLD = 3
COOL_DOWN_S = 30.0
BREAKER = CircuitBreakerConfig(failure_threshold=THRESHOLD, cool_down_s=COOL_DOWN_S)


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def _state(breaker: CircuitBreaker) -> BreakerState:
    # A function call keeps mypy from narrowing the property across the state changes under test.
    return breaker.state


def _config(**overrides: object) -> HttpClientConfig:
    return HttpClientConfig.model_validate(
        {"base_url": "https://api.example.test", "retry": {"max_attempts": 4}, **overrides}
    )


def test_full_jitter_spreads_retry_delays_between_zero_and_the_ceiling() -> None:
    backoff = Backoff(base_delay_ms=1_000, multiplier=2.0, max_delay_ms=30_000)

    assert backoff.delay_ms(2, uniform=0.0) == 0
    assert backoff.delay_ms(2, uniform=0.5) == 2_000
    assert backoff.delay_ms(2, uniform=0.999999) == 3_999
    assert backoff.delay_ms(20, uniform=0.5) == 15_000


def test_client_retry_waits_use_the_jittered_backoff_and_stretch_retry_after() -> None:
    answers = iter(
        [
            httpx.Response(503),
            httpx.Response(503, headers={"Retry-After": "10"}),
            httpx.Response(200, json={}),
        ]
    )
    waits: list[float] = []
    http = TrellisHttpClient(
        _config(),
        transport=httpx.MockTransport(lambda _request: next(answers)),
        sleep=waits.append,
        uniform=lambda: 0.5,
    )

    http.request("GET", "/api/ping")

    # attempt 1: ceiling 1000 ms * 0.5; attempt 2: Retry-After 10 s stretched by 0.5 * 0.5.
    assert waits == [0.5, pytest.approx(12.5)]


def test_breaker_opens_after_consecutive_overload_and_fails_fast() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(503)

    clock = Clock()
    http = TrellisHttpClient(
        _config(),
        transport=httpx.MockTransport(handler),
        sleep=lambda _s: None,
        breaker=CircuitBreaker(BREAKER, clock=clock),
    )

    with pytest.raises(CircuitOpenError):
        http.request("GET", "/api/ping")

    assert len(sent) == THRESHOLD
    with pytest.raises(CircuitOpenError):
        http.request("GET", "/api/other")
    assert len(sent) == THRESHOLD


def test_open_breaker_lets_one_probe_through_after_the_cool_down_then_closes() -> None:
    clock = Clock()
    breaker = CircuitBreaker(BREAKER, clock=clock)
    for _ in range(THRESHOLD):
        breaker.record_failure()
    assert _state(breaker) is BreakerState.OPEN

    with pytest.raises(CircuitOpenError) as refused:
        breaker.before_call()
    assert refused.value.retry_after_s == COOL_DOWN_S

    clock.now += COOL_DOWN_S
    breaker.before_call()
    assert _state(breaker) is BreakerState.HALF_OPEN
    with pytest.raises(CircuitOpenError):
        breaker.before_call()

    breaker.record_success()
    assert _state(breaker) is BreakerState.CLOSED
    breaker.before_call()


def test_failed_probe_reopens_the_breaker_for_another_cool_down() -> None:
    clock = Clock()
    breaker = CircuitBreaker(BREAKER, clock=clock)
    for _ in range(THRESHOLD):
        breaker.record_failure()
    clock.now += COOL_DOWN_S
    breaker.before_call()

    breaker.record_failure()

    assert _state(breaker) is BreakerState.OPEN
    with pytest.raises(CircuitOpenError):
        breaker.before_call()
    clock.now += COOL_DOWN_S
    breaker.before_call()


def test_a_client_error_response_counts_as_the_backend_answering() -> None:
    clock = Clock()
    breaker = CircuitBreaker(BREAKER, clock=clock)
    answers = iter([503, 503, 404, 503, 503])
    http = TrellisHttpClient(
        _config(retry={"max_attempts": 1}),
        transport=httpx.MockTransport(lambda _request: httpx.Response(next(answers))),
        sleep=lambda _s: None,
        breaker=breaker,
    )

    for _ in range(5):
        with pytest.raises(ApiError):
            http.request("GET", "/api/ping")

    assert _state(breaker) is BreakerState.CLOSED


def test_connection_failures_count_towards_opening_the_circuit() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    breaker = CircuitBreaker(BREAKER, clock=Clock())
    http = TrellisHttpClient(
        _config(),
        transport=httpx.MockTransport(refuse),
        sleep=lambda _s: None,
        breaker=breaker,
    )

    with pytest.raises(CircuitOpenError):
        http.request("GET", "/api/ping")

    assert _state(breaker) is BreakerState.OPEN


def test_disabled_breaker_never_blocks() -> None:
    breaker = CircuitBreaker(CircuitBreakerConfig(enabled=False, failure_threshold=1))

    breaker.record_failure()
    breaker.before_call()

    assert _state(breaker) is BreakerState.CLOSED
