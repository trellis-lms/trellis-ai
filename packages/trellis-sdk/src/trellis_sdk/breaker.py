"""A small circuit breaker so workers stop adding load to a backend that is shedding it.

Retries with backoff protect one request; the breaker protects the backend from every worker at
once. After ``failure_threshold`` consecutive overload signals (429, 503, or no response at all)
it opens and calls fail fast with :class:`CircuitOpenError` for ``cool_down_s``. It then lets
exactly one probe request through (half-open): a success closes it, a failure opens it again for
another cool-down. A response that is not an overload signal, even a 4xx, proves the backend is
answering and resets the count.
"""

import threading
import time
from collections.abc import Callable
from enum import StrEnum
from typing import Final

from trellis_core.config import ConfigModel
from trellis_core.logs import get_logger
from trellis_sdk.errors import CircuitOpenError

DEFAULT_FAILURE_THRESHOLD: Final = 5
DEFAULT_COOL_DOWN_S: Final = 30.0

_log = get_logger(__name__)


class BreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreakerConfig(ConfigModel):
    enabled: bool = True
    failure_threshold: int = DEFAULT_FAILURE_THRESHOLD
    """Consecutive 429/503/connection failures that open the circuit."""
    cool_down_s: float = DEFAULT_COOL_DOWN_S
    """How long calls fail fast before one probe is allowed."""


class CircuitBreaker:
    def __init__(
        self,
        config: CircuitBreakerConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if config.failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if config.cool_down_s <= 0:
            raise ValueError("cool_down_s must be > 0")
        self._config = config
        self._clock = clock
        self._lock = threading.Lock()
        self._state = BreakerState.CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._probe_started_at = 0.0
        self._probe_in_flight = False

    @property
    def state(self) -> BreakerState:
        with self._lock:
            return self._state

    def before_call(self) -> None:
        """Raises :class:`CircuitOpenError` when the call must fail fast; claims the probe slot."""
        if not self._config.enabled:
            return
        with self._lock:
            if self._state is BreakerState.CLOSED:
                return
            remaining = self._config.cool_down_s - (self._clock() - self._opened_at)
            if self._state is BreakerState.OPEN and remaining <= 0:
                self._state = BreakerState.HALF_OPEN
                self._probe_in_flight = False
            if self._state is BreakerState.HALF_OPEN:
                # A probe that never reported back (an error outside HTTP) must not wedge the
                # breaker: after one more cool-down another probe may go.
                stale = self._clock() - self._probe_started_at >= self._config.cool_down_s
                if not self._probe_in_flight or stale:
                    self._probe_in_flight = True
                    self._probe_started_at = self._clock()
                    return
            raise CircuitOpenError(max(0.0, remaining))

    def record_success(self) -> None:
        if not self._config.enabled:
            return
        with self._lock:
            if self._state is not BreakerState.CLOSED:
                _log.info("circuit closed: the backend answers again")
            self._state = BreakerState.CLOSED
            self._failures = 0
            self._probe_in_flight = False

    def record_failure(self) -> None:
        if not self._config.enabled:
            return
        with self._lock:
            self._failures += 1
            probe_failed = self._state is BreakerState.HALF_OPEN
            if probe_failed or self._failures >= self._config.failure_threshold:
                if self._state is not BreakerState.OPEN:
                    _log.warning(
                        "circuit opened: the backend is overloaded or unreachable",
                        failures=self._failures,
                        cool_down_s=self._config.cool_down_s,
                    )
                self._state = BreakerState.OPEN
                self._opened_at = self._clock()
                self._probe_in_flight = False
