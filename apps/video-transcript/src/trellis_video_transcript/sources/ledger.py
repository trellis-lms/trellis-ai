"""What the router tells whoever keeps the accounts: reservations, results and cool-downs.

A paid call is reserved before it is made and settled after it, so the backend's daily caps hold
across restarts and parallel workers. When the backend does not answer, free sources still run and
paid ones are skipped.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from pydantic import ValidationError

from trellis_core.errors import TrellisError
from trellis_core.logs import get_logger
from trellis_sdk.generated.models.caption_source import ReportCaptionStatusRequest
from trellis_sdk.generated.resources.caption_source import CaptionSourceResource
from trellis_sdk.spend import Admission, CallBudget, CallOutcome, Reservation
from trellis_video_transcript.sources.base import Provider, SourceName

_log = get_logger(__name__)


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

    def __init__(self, resource: CaptionSourceResource) -> None:
        self._resource = resource
        self._budget = CallBudget(resource)

    def reserve(self, call: Call) -> Reservation:
        key = f"{call.event_id}:{call.source.value}:{call.attempt}"
        return self._budget.reserve(
            _wire_name(call.source), key, call.cost_micros, is_paid=call.is_paid
        )

    def settle(
        self, reservation: Reservation, outcome: CallOutcome, cost_micros: int, duration_ms: int
    ) -> None:
        self._budget.settle(reservation, outcome, cost_micros, duration_ms)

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
