"""What the router tells whoever keeps the accounts: reservations, results and cool-downs.

A paid call is reserved before it is made and settled after it, so the backend's daily caps hold
across restarts and parallel workers. When the backend does not answer, free sources still run and
paid ones are skipped.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol

from pydantic import ValidationError

from trellis_core.errors import TrellisError
from trellis_core.logs import get_logger
from trellis_sdk.generated.models.caption_source import (
    ReportCaptionStatusRequest,
    ReserveCaptionCallRequest,
    SettleCaptionCallRequest,
)
from trellis_sdk.generated.resources.caption_source import CaptionSourceResource
from trellis_video_transcript.sources.base import Provider, SourceName

_log = get_logger(__name__)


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
    """Switched off since the policy was read, or the backend could not be asked."""


@dataclass(frozen=True)
class Reservation:
    admission: Admission
    key: str | None = None
    """``None`` when nothing was reserved, so there is nothing to settle."""


@dataclass(frozen=True)
class Call:
    """One call about to be made to a source."""

    source: SourceName
    is_paid: bool
    cost_micros: int
    event_id: str
    attempt: int


class CallLedger(Protocol):
    def reserve(self, call: Call) -> Reservation: ...

    def settle(
        self, reservation: Reservation, outcome: CallOutcome, cost_micros: int, duration_ms: int
    ) -> None: ...

    def rest(self, source: SourceName, until: datetime, revision: str | None) -> None:
        """``revision`` names the key that earned the cool-down; ``None`` for a free source."""
        ...

    def reject_key(self, provider: Provider, revision: str) -> None: ...


class NoLedger:
    """A local dry run: nothing is reserved or reported."""

    def reserve(self, call: Call) -> Reservation:
        return Reservation(Admission.GRANTED)

    def settle(
        self, reservation: Reservation, outcome: CallOutcome, cost_micros: int, duration_ms: int
    ) -> None:
        pass

    def rest(self, source: SourceName, until: datetime, revision: str | None) -> None:
        pass

    def reject_key(self, provider: Provider, revision: str) -> None:
        pass


class BackendLedger:
    """Reports never fail a request: an unsettled reservation stays counted, which spends less."""

    _CAPS: frozenset[str] = frozenset({"CALL_CAP", "COST_CAP"})

    def __init__(self, resource: CaptionSourceResource) -> None:
        self._resource = resource

    def reserve(self, call: Call) -> Reservation:
        key = f"{call.event_id}:{call.source.value}:{call.attempt}"
        body = ReserveCaptionCallRequest.model_validate(
            {"key": key, "costMicros": call.cost_micros}
        )
        try:
            answer = self._resource.reserve_caption_call(_wire_name(call.source), body)
        except (TrellisError, ValidationError) as exc:
            _log.warning(
                "could not reserve a caption call",
                source=call.source.value,
                reason=type(exc).__name__,
                skipped=call.is_paid,
            )
            return Reservation(Admission.REFUSED if call.is_paid else Admission.GRANTED)
        if answer.granted:
            return Reservation(Admission.GRANTED, key)
        refusal = answer.refusal.value if answer.refusal is not None else ""
        _log.info("caption call refused", source=call.source.value, refusal=refusal)
        return Reservation(Admission.CAPPED if refusal in self._CAPS else Admission.REFUSED)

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
            _log.warning("could not settle a caption call", reason=type(exc).__name__)

    def rest(self, source: SourceName, until: datetime, revision: str | None) -> None:
        key_revision = None if revision is None else int(revision)
        self._report(
            {"rests": [{"source": _wire_name(source), "until": until, "keyRevision": key_revision}]}
        )

    def reject_key(self, provider: Provider, revision: str) -> None:
        self._report({"rejectedKeys": [{"provider": provider.value, "revision": int(revision)}]})

    def _report(self, body: dict[str, object]) -> None:
        try:
            self._resource.report_caption_status(ReportCaptionStatusRequest.model_validate(body))
        except (TrellisError, ValidationError) as exc:
            _log.warning("could not report a caption source status", reason=type(exc).__name__)


def _wire_name(source: SourceName) -> Literal["YOUTUBE", "DAMI", "SUPADATA"]:
    match source:
        case SourceName.YOUTUBE:
            return "YOUTUBE"
        case SourceName.DAMI:
            return "DAMI"
        case SourceName.SUPADATA:
            return "SUPADATA"
