"""What the jobs translating at the same time share about each provider."""

import threading
import time
from collections.abc import Callable

from trellis_video_transcript.translation.constants import (
    COOL_DOWN_S,
    DEFAULT_CALLS_PER_PROVIDER,
    LlmProvider,
)


class ProviderPool:
    """Bounds the calls to each provider across jobs, and remembers which one just failed."""

    def __init__(
        self,
        calls_per_provider: int = DEFAULT_CALLS_PER_PROVIDER,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._slots = {
            provider: threading.BoundedSemaphore(calls_per_provider) for provider in LlmProvider
        }
        self._clock = clock
        self._cool_until: dict[LlmProvider, float] = {}

    def acquire(self, provider: LlmProvider, timeout_s: float | None) -> bool:
        """Waits for one of the provider's slots; ``False`` when none came free in time."""
        return self._slots[provider].acquire(timeout=timeout_s)

    def release(self, provider: LlmProvider) -> None:
        self._slots[provider].release()

    def cool_down(self, provider: LlmProvider) -> None:
        """For a while it is asked after the others."""
        self._cool_until[provider] = self._clock() + COOL_DOWN_S

    def is_cooling(self, provider: LlmProvider) -> bool:
        return self._cool_until.get(provider, 0.0) > self._clock()
