"""When "no captions" is final, what a call is booked at and what a failure reports."""

import contextlib
from datetime import timedelta

import pytest

from tests.trellis_video_transcript.fakes import (
    CAPTIONS,
    CHANGED_AT,
    NOW,
    REQUEST,
    FakeCatalog,
    FakeLedger,
    FakeSource,
    dami,
    youtube,
)
from trellis_video_transcript.errors import (
    CaptionsRefusedError,
    SourceUnavailableError,
    UpstreamUnavailableError,
)
from trellis_video_transcript.model import Captions, FailureCode, TranscriptRequest
from trellis_video_transcript.sources.base import SourceName
from trellis_video_transcript.sources.ledger import Admission
from trellis_video_transcript.sources.router import (
    CaptionSourceRouter,
    CatalogSnapshot,
    RoutedSource,
)


def _refusal(router: CaptionSourceRouter) -> CaptionsRefusedError:
    with pytest.raises(CaptionsRefusedError) as raised:
        router.fetch(REQUEST)
    return raised.value


def _router(*sources: RoutedSource, ledger: FakeLedger | None = None) -> CaptionSourceRouter:
    return CaptionSourceRouter(FakeCatalog(*sources), ledger or FakeLedger(), lambda: NOW)


@pytest.mark.parametrize(
    ("admission", "code"),
    [
        (Admission.CAPPED, FailureCode.RATE_LIMITED),
        (Admission.REFUSED, FailureCode.UPSTREAM_ERROR),
    ],
)
def test_no_captions_is_not_final_without_a_reservation(
    admission: Admission, code: FailureCode
) -> None:
    ledger = FakeLedger({SourceName.DAMI: admission})
    router = _router(youtube(FailureCode.NO_CAPTIONS), dami(CAPTIONS), ledger=ledger)

    assert _refusal(router).code is code


def test_no_captions_is_not_final_while_a_source_rests() -> None:
    resting = dami(CAPTIONS, resting_until=NOW + timedelta(minutes=1))

    refusal = _refusal(_router(youtube(FailureCode.NO_CAPTIONS), resting))

    assert refusal.code is FailureCode.RATE_LIMITED
    assert refusal.sources_changed_at == CHANGED_AT


def test_no_captions_carries_the_reason_a_source_failed() -> None:
    failed = dami(SourceUnavailableError(FailureCode.TIMEOUT, "slow"))

    refusal = _refusal(_router(youtube(FailureCode.NO_CAPTIONS), failed))

    assert refusal.code is FailureCode.TIMEOUT


def test_no_captions_is_not_final_before_the_policy_was_read() -> None:
    catalog = FakeCatalog(youtube(FailureCode.NO_CAPTIONS), unread=True)

    refusal = _refusal(CaptionSourceRouter(catalog, FakeLedger()))

    assert refusal.code is FailureCode.UPSTREAM_ERROR


def test_a_refused_key_leaves_no_captions_final() -> None:
    refused = SourceUnavailableError(FailureCode.UPSTREAM_ERROR, "401", key_rejected=True)
    router = _router(youtube(FailureCode.NO_CAPTIONS), dami(refused))

    during = _refusal(router)
    after = _refusal(router)

    assert during.code is FailureCode.NO_CAPTIONS
    assert after.code is FailureCode.NO_CAPTIONS


def test_a_wrong_language_stays_final() -> None:
    failed = dami(SourceUnavailableError(FailureCode.TIMEOUT, "slow"))

    refusal = _refusal(_router(youtube(FailureCode.LANGUAGE_UNAVAILABLE), failed))

    assert refusal.code is FailureCode.LANGUAGE_UNAVAILABLE


def test_no_answer_at_all_is_retried_and_names_the_policy() -> None:
    blocked = youtube(SourceUnavailableError(FailureCode.UPSTREAM_BLOCKED, "blocked"))

    with pytest.raises(UpstreamUnavailableError) as raised:
        _router(blocked).fetch(REQUEST)

    assert raised.value.sources_changed_at == CHANGED_AT


def test_a_failure_names_the_policy_the_fetch_started_with() -> None:
    catalog = FakeCatalog()

    class Reloading(FakeSource):
        def fetch(self, request: TranscriptRequest) -> Captions:
            catalog.current = CatalogSnapshot((), NOW)
            return super().fetch(request)

    source = Reloading(FailureCode.NO_CAPTIONS)
    catalog.current = CatalogSnapshot(
        (RoutedSource(SourceName.YOUTUBE, source, is_paid=False),), CHANGED_AT
    )

    assert _refusal(CaptionSourceRouter(catalog)).sources_changed_at == CHANGED_AT


@pytest.mark.parametrize(
    ("answer", "cost"),
    [
        (CAPTIONS, 900),
        (FailureCode.NO_CAPTIONS, 0),
        (SourceUnavailableError(FailureCode.TIMEOUT, "slow"), 2000),
    ],
)
def test_a_call_is_booked_at_what_it_cost(answer: object, cost: int) -> None:
    assert isinstance(answer, type(CAPTIONS) | FailureCode | SourceUnavailableError)
    ledger = FakeLedger()
    router = _router(dami(answer), ledger=ledger)

    with contextlib.suppress(CaptionsRefusedError, UpstreamUnavailableError):
        router.fetch(REQUEST)

    assert ledger.costs == [cost]


@pytest.mark.parametrize(
    ("rest", "reported"),
    [(timedelta(hours=1), timedelta(hours=1)), (timedelta(days=20), timedelta(hours=23))],
)
def test_a_rest_names_its_key_and_stays_within_a_day(rest: timedelta, reported: timedelta) -> None:
    ledger = FakeLedger()
    limited = dami(SourceUnavailableError(FailureCode.RATE_LIMITED, "limit", rest))

    with pytest.raises(UpstreamUnavailableError):
        _router(limited, ledger=ledger).fetch(REQUEST)

    assert ledger.rests == [(SourceName.DAMI, NOW + reported, "7")]
