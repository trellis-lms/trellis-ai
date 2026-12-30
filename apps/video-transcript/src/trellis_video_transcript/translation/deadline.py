"""How long a translation job may run."""

import time
from collections.abc import Callable


class Deadline:
    """Ends ``total_s`` after the job started, or ``stall_s`` after its last translated batch: a long
    transcript that keeps coming goes on, one that gets no answer does not."""

    def __init__(
        self, *, stall_s: float, total_s: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._stall_s = stall_s
        self._clock = clock
        self._ends_at = clock() + total_s
        self._stalls_at = clock() + stall_s

    def remaining_s(self) -> float:
        return max(0.0, min(self._ends_at, self._stalls_at) - self._clock())

    def progressed(self) -> None:
        self._stalls_at = self._clock() + self._stall_s
