"""Which availability sources exist and how each is built; adding one is an adapter plus an entry.

Supadata is not one of them: its video metadata says nothing about privacy, embedding or age limits.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import SecretStr

from trellis_core.env_vars import TrellisSettings
from trellis_core.logs import get_logger
from trellis_video_public_sort.availability.apify import ApifyAvailabilitySource
from trellis_video_public_sort.availability.base import (
    Availability,
    AvailabilitySource,
    AvailabilityUnknownError,
    SourceName,
)

_log = get_logger(__name__)


@dataclass(frozen=True)
class SourceEntry:
    key: Callable[[TrellisSettings], SecretStr | None]
    build: Callable[[SecretStr], AvailabilitySource]


REGISTRY: Final[Mapping[SourceName, SourceEntry]] = {
    SourceName.APIFY: SourceEntry(lambda settings: settings.apify_token, ApifyAvailabilitySource),
}


class AvailabilityLookup:
    """Asks the sources in order until one answers."""

    def __init__(self, sources: Sequence[tuple[SourceName, AvailabilitySource]]) -> None:
        self._sources = tuple(sources)

    @property
    def names(self) -> tuple[SourceName, ...]:
        return tuple(name for name, _ in self._sources)

    def check(self, video_id: str) -> Availability:
        for name, source in self._sources:
            try:
                found = source.check(video_id)
            except AvailabilityUnknownError as exc:
                _log.warning("availability source failed", source=name.value, reason=str(exc))
                continue
            if found is not None:
                return found
        raise AvailabilityUnknownError("no source could say")

    def close(self) -> None:
        for _, source in self._sources:
            source.close()


def build_lookup(names: Sequence[SourceName], settings: TrellisSettings) -> AvailabilityLookup:
    """The configured order, skipping (and logging) the sources without a key.

    With none left the worker still sorts the videos whose availability the backend already has.
    """
    built: list[tuple[SourceName, AvailabilitySource]] = []
    for name in names:
        entry = REGISTRY[name]
        key = entry.key(settings)
        if key is None:
            _log.warning("availability source skipped: its key is not set", source=name.value)
            continue
        built.append((name, entry.build(key)))
    if not built:
        _log.warning("no availability source: videos of unknown availability cannot be answered")
    return AvailabilityLookup(built)
