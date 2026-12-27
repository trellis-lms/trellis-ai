"""A paid call is reserved against the backend's daily caps before it is made and settled after it.

The caps live in the backend, so they hold across restarts and parallel workers. Neither step ever
fails the work it pays for: a paid call the backend cannot grant is skipped, and an unsettled
reservation stays counted, which spends less.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal

from pydantic import ValidationError

from trellis_core.errors import TrellisError
from trellis_core.logs import get_logger
from trellis_sdk.generated.models.caption_source import (
    ReserveCaptionCallRequest,
    SettleCaptionCallRequest,
)
from trellis_sdk.generated.resources.caption_source import CaptionSourceResource

_log = get_logger(__name__)

#: The names the backend keeps caps under.
type SpendSource = Literal["YOUTUBE", "DAMI", "SUPADATA", "AVAILABILITY"]

_CAPS: Final[frozenset[str]] = frozenset({"CALL_CAP", "COST_CAP"})


class CallOutcome(StrEnum):
    """``outcome`` of a settled reservation (backend contract)."""

    SUCCEEDED = "SUCCEEDED"
    NO_CAPTIONS = "NO_CAPTIONS"
    BLOCKED = "BLOCKED"
    RATE_LIMITED = "RATE_LIMITED"
    TIMEOUT = "TIMEOUT"
    FAILED = "FAILED"


class Admission(StrEnum):
    GRANTED = "GRANTED"
    CAPPED = "CAPPED"
    """Today's cap is used up."""
    REFUSED = "REFUSED"
    """Switched off, or the backend could not be asked."""


@dataclass(frozen=True)
class Reservation:
    admission: Admission
    key: str | None = None
    """``None`` when nothing was reserved, so there is nothing to settle."""


class CallBudget:
    def __init__(self, resource: CaptionSourceResource) -> None:
        self._resource = resource

    def reserve(
        self, source: SpendSource, key: str, cost_micros: int, *, is_paid: bool = True
    ) -> Reservation:
        """``key`` names this one call; ``cost_micros`` is the most it may cost. A free call still
        runs when the backend cannot be asked, a paid one does not."""
        body = ReserveCaptionCallRequest.model_validate({"key": key, "costMicros": cost_micros})
        try:
            answer = self._resource.reserve_caption_call(source, body)
        except (TrellisError, ValidationError) as exc:
            _log.warning(
                "could not reserve a paid call",
                source=source,
                reason=type(exc).__name__,
                skipped=is_paid,
            )
            return Reservation(Admission.REFUSED if is_paid else Admission.GRANTED)
        if answer.granted:
            return Reservation(Admission.GRANTED, key)
        refusal = answer.refusal.value if answer.refusal is not None else ""
        _log.info("paid call refused", source=source, refusal=refusal)
        return Reservation(Admission.CAPPED if refusal in _CAPS else Admission.REFUSED)

    def settle(
        self, reservation: Reservation, outcome: CallOutcome, cost_micros: int, duration_ms: int
    ) -> None:
        if reservation.key is None:
            return
        body = SettleCaptionCallRequest.model_validate(
            {"outcome": outcome.value, "costMicros": cost_micros, "durationMs": duration_ms}
        )
        try:
            self._resource.settle_caption_call(reservation.key, body)
        except (TrellisError, ValidationError) as exc:
            _log.warning("could not settle a paid call", reason=type(exc).__name__)
