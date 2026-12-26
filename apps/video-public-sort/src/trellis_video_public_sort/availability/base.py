"""What every availability source shares: its names and the contract the lookup relies on."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from trellis_core.errors import TransientError
from trellis_sdk.generated.models.common import Privacy


class SourceName(StrEnum):
    """The sources that have an adapter here, as written in ``[worker] sources``."""

    APIFY = "apify"


@dataclass(frozen=True, slots=True)
class Availability:
    """``None`` means the source did not say, which is never filled in."""

    privacy: Privacy | None
    embeddable: bool | None
    age_restricted: bool | None


class AvailabilityUnknownError(TransientError):
    """No source could say: nothing is reported, and the event is tried again."""


class AvailabilitySource(Protocol):
    def check(self, video_id: str) -> Availability | None:
        """``None`` when the source has no answer; raises :class:`AvailabilityUnknownError` when it
        cannot be asked."""
        ...

    def close(self) -> None: ...
