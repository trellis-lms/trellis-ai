"""Which availability sources exist and how each is built; adding one is an adapter plus an entry.

Supadata is not one of them: its video metadata says nothing about privacy, embedding or age limits.
"""

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import SecretStr, ValidationError

from trellis_core.errors import TrellisError
from trellis_core.logs import get_logger
from trellis_embedding.video_public_sort.availability.apify import ApifyAvailabilitySource
from trellis_embedding.video_public_sort.availability.base import (
    Availability,
    AvailabilityDeferredError,
    AvailabilitySource,
    AvailabilityUnknownError,
    SourceName,
)
from trellis_embedding.video_public_sort.constants import KEY_TTL_S
from trellis_sdk.generated.resources.caption_source import CaptionSourceResource
from trellis_sdk.provider_keys import SavedKey, read_saved_keys
from trellis_sdk.spend import CallBudget

_log = get_logger(__name__)


type Keys = Callable[[], Mapping[str, SavedKey]]
"""The connected accounts by provider; raises when they cannot be read."""


@dataclass(frozen=True)
class SourceEntry:
    provider: str
    """Whose connected account pays for it."""
    build: Callable[[SecretStr, CallBudget], AvailabilitySource]


REGISTRY: Final[Mapping[SourceName, SourceEntry]] = {
    SourceName.APIFY: SourceEntry("APIFY", ApifyAvailabilitySource),
}


class SavedKeys:
    """The connected accounts, read again at most a minute later; a failed read keeps the last."""

    def __init__(
        self, resource: CaptionSourceResource, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._resource = resource
        self._clock = clock
        self._keys: Mapping[str, SavedKey] | None = None
        self._read_at = 0.0

    def __call__(self) -> Mapping[str, SavedKey]:
        if self._keys is None or self._clock() - self._read_at >= KEY_TTL_S:
            try:
                self._keys = read_saved_keys(self._resource)
                self._read_at = self._clock()
            except (TrellisError, ValidationError) as exc:
                if self._keys is None:
                    raise AvailabilityUnknownError("the connected accounts were not read") from exc
                _log.warning("provider keys not read, keeping the last", reason=type(exc).__name__)
        return self._keys


class ConnectedSource:
    """A source paying with the connected account, rebuilt when its key is replaced."""

    def __init__(self, entry: SourceEntry, keys: Keys, budget: CallBudget) -> None:
        self._entry = entry
        self._keys = keys
        self._budget = budget
        self._built: tuple[str, AvailabilitySource] | None = None

    def check(self, video_id: str) -> Availability | None:
        key = self._keys().get(self._entry.provider)
        if key is None:
            raise AvailabilityDeferredError(f"{self._entry.provider} is not connected")
        if self._built is None or self._built[0] != key.revision:
            self.close()
            self._built = (key.revision, self._entry.build(key.value, self._budget))
        return self._built[1].check(video_id)

    def close(self) -> None:
        if self._built is not None:
            self._built[1].close()
            self._built = None


class AvailabilityLookup:
    """Asks the sources in order until one answers."""

    def __init__(self, sources: Sequence[tuple[SourceName, AvailabilitySource]]) -> None:
        self._sources = tuple(sources)

    @property
    def names(self) -> tuple[SourceName, ...]:
        return tuple(name for name, _ in self._sources)

    def check(self, video_id: str) -> Availability:
        deferred: AvailabilityDeferredError | None = None
        for name, source in self._sources:
            try:
                found = source.check(video_id)
            except AvailabilityUnknownError as exc:
                _log.warning("availability source failed", source=name.value, reason=str(exc))
                if isinstance(exc, AvailabilityDeferredError):
                    deferred = exc
                continue
            if found is not None:
                return found
        if deferred is not None:
            raise deferred
        raise AvailabilityUnknownError("no source could say")

    def close(self) -> None:
        for _, source in self._sources:
            source.close()


def build_lookup(names: Sequence[SourceName], keys: Keys, budget: CallBudget) -> AvailabilityLookup:
    """The configured order, each source paying with the account connected when it is asked."""
    return AvailabilityLookup(
        [(name, ConnectedSource(REGISTRY[name], keys, budget)) for name in names]
    )
