"""Stand-ins for the caption sources, the ledger and the backend."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from trellis_sdk.generated.models.caption_source import (
    CaptionPolicyView,
    ReportCaptionStatusRequest,
    WorkerProviderKeyView,
)
from trellis_sdk.generated.resources.caption_source import CaptionSourceResource
from trellis_sdk.spend import Admission, CallOutcome, Reservation
from trellis_video_transcript.errors import CaptionsRefusedError, SourceUnavailableError
from trellis_video_transcript.model import Captions, FailureCode, TrackKind, TranscriptRequest
from trellis_video_transcript.sources.base import Provider, SourceName
from trellis_video_transcript.sources.ledger import Call
from trellis_video_transcript.sources.router import CatalogSnapshot, RoutedSource

NOW = datetime(2030, 1, 1, tzinfo=UTC)
CHANGED_AT = NOW - timedelta(days=1)
REQUEST = TranscriptRequest("1", "abcdefghijk", "es", None, event_id="event")
CAPTIONS = Captions(TrackKind.MANUAL, "es", (), None)


class FakeSource:
    def __init__(self, answer: Captions | FailureCode | SourceUnavailableError) -> None:
        self.answer = answer
        self.calls = 0

    def fetch(self, request: TranscriptRequest) -> Captions:
        self.calls += 1
        if isinstance(self.answer, SourceUnavailableError):
            raise self.answer
        if isinstance(self.answer, FailureCode):
            raise CaptionsRefusedError(self.answer)
        return self.answer

    def close(self) -> None:
        pass


def youtube(answer: Captions | FailureCode | SourceUnavailableError) -> RoutedSource:
    return RoutedSource(SourceName.YOUTUBE, FakeSource(answer), is_paid=False)


def dami(
    answer: Captions | FailureCode | SourceUnavailableError,
    resting_until: datetime | None = None,
) -> RoutedSource:
    return RoutedSource(
        SourceName.DAMI,
        FakeSource(answer),
        is_paid=True,
        provider=Provider.APIFY,
        revision="7",
        cost_micros=2000,
        price_micros=900,
        resting_until=resting_until,
    )


class FakeCatalog:
    def __init__(self, *sources: RoutedSource, unread: bool = False) -> None:
        self.current = CatalogSnapshot(sources, CHANGED_AT, unread)

    def snapshot(self) -> CatalogSnapshot:
        return self.current

    def close(self) -> None:
        pass


class FakeLedger:
    def __init__(self, admissions: dict[SourceName, Admission] | None = None) -> None:
        self.admissions = admissions or {}
        self.costs: list[int] = []
        self.rests: list[tuple[SourceName, datetime, str | None]] = []

    def reserve(self, call: Call) -> Reservation:
        return Reservation(self.admissions.get(call.source, Admission.GRANTED), "key")

    def settle(
        self, reservation: Reservation, outcome: CallOutcome, cost_micros: int, duration_ms: int
    ) -> None:
        self.costs.append(cost_micros)

    def rest(self, source: SourceName, until: datetime, revision: str | None) -> None:
        self.rests.append((source, until, revision))

    def reject_key(self, provider: Provider, revision: str) -> None:
        pass


class FakeBackend(CaptionSourceResource):
    def __init__(self, policy: CaptionPolicyView, keys: Sequence[WorkerProviderKeyView]) -> None:
        self.policy = policy
        self.keys = list(keys)
        self.reports: list[ReportCaptionStatusRequest] = []

    def get_caption_policy(self) -> CaptionPolicyView:
        return self.policy

    def read_provider_keys(self) -> list[WorkerProviderKeyView]:
        return self.keys

    def report_caption_status(self, body: ReportCaptionStatusRequest) -> None:
        self.reports.append(body)
