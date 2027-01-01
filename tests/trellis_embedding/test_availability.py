"""What the scraper says, and only that, becomes the availability; no key is needed."""

import contextlib
import json

import httpx
import pytest
from pydantic import SecretStr

from tests.trellis_embedding.fakes import FakeBudget, FakeSource
from trellis_core.errors import TrellisError
from trellis_embedding.video_public_sort.availability.apify import ApifyAvailabilitySource
from trellis_embedding.video_public_sort.availability.base import (
    Availability,
    AvailabilityDeferredError,
    AvailabilityUnknownError,
    SourceName,
)
from trellis_embedding.video_public_sort.availability.registry import (
    AvailabilityLookup,
    ConnectedSource,
    SavedKeys,
    SourceEntry,
    build_lookup,
)
from trellis_embedding.video_public_sort.constants import APIFY_REFERENCE_VIDEO_ID
from trellis_sdk.generated.models.caption_source import WorkerProviderKeyView
from trellis_sdk.generated.models.common import Privacy
from trellis_sdk.generated.resources.caption_source import CaptionSourceResource
from trellis_sdk.provider_keys import SavedKey
from trellis_sdk.spend import Admission, CallBudget, CallOutcome

_ID = "dQw4w9WgXcQ"
_TOKEN = SecretStr("test-token")
_OPEN = Availability(Privacy.PUBLIC, True, False)


def _source(
    *answers: tuple[int, object], budget: FakeBudget | None = None
) -> tuple[ApifyAvailabilitySource, list[list[str]]]:
    asked: list[list[str]] = []
    left = iter(answers)

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-token"
        assert "test-token" not in str(request.url)
        asked.append(json.loads(request.content)["videoIds"])
        status, body = next(left)
        return httpx.Response(status, json=body)

    source = ApifyAvailabilitySource(_TOKEN, budget or FakeBudget(), httpx.MockTransport(answer))
    return source, asked


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (
            {
                "isPrivate": False,
                "isUnlisted": False,
                "playableInEmbed": True,
                "isFamilySafe": True,
            },
            _OPEN,
        ),
        (
            {
                "isPrivate": False,
                "isUnlisted": True,
                "playableInEmbed": False,
                "isFamilySafe": True,
            },
            Availability(Privacy.UNLISTED, False, False),
        ),
        # An age-gated video comes without the embedding field.
        (
            {"isPrivate": False, "isUnlisted": False, "isFamilySafe": False},
            Availability(Privacy.PUBLIC, None, True),
        ),
        ({"isPrivate": True}, Availability(Privacy.PRIVATE, None, None)),
        ({}, None),
    ],
)
def test_the_answer_is_mapped_without_guessing(
    item: dict[str, object], expected: Availability | None
) -> None:
    source, _ = _source((201, [{"id": _ID, **item}]))

    assert source.check(_ID) == expected


@pytest.mark.parametrize("first", [(201, []), (400, {"error": {"type": "run-failed"}})])
def test_a_video_missing_beside_the_reference_is_private(first: tuple[int, object]) -> None:
    source, asked = _source(first, (201, [{"id": APIFY_REFERENCE_VIDEO_ID}]))

    assert source.check(_ID) == Availability(Privacy.PRIVATE, None, None)
    assert asked == [[_ID], [_ID, APIFY_REFERENCE_VIDEO_ID]]


@pytest.mark.parametrize("second", [(201, []), (400, {"error": {"type": "run-failed"}})])
def test_a_broken_actor_never_makes_a_video_private(second: tuple[int, object]) -> None:
    source, _ = _source((400, {}), second)

    with pytest.raises(AvailabilityUnknownError):
        source.check(_ID)


@pytest.mark.parametrize(("body", "status"), [({"error": "x"}, 402), ({"not": "a list"}, 201)])
def test_a_refusal_or_an_odd_body_is_retried(body: object, status: int) -> None:
    source, asked = _source((status, body))

    with pytest.raises(AvailabilityUnknownError):
        source.check(_ID)
    assert len(asked) == 1


def test_the_next_source_is_asked_when_one_cannot_answer() -> None:
    lookup = AvailabilityLookup(
        [
            (SourceName.APIFY, FakeSource(AvailabilityUnknownError("down"))),
            (SourceName.APIFY, FakeSource(None)),
            (SourceName.APIFY, FakeSource(_OPEN)),
        ]
    )

    assert lookup.check(_ID) == _OPEN


def test_a_cap_is_still_told_apart_after_the_other_sources_failed() -> None:
    lookup = AvailabilityLookup(
        [
            (SourceName.APIFY, FakeSource(AvailabilityDeferredError("cap"))),
            (SourceName.APIFY, FakeSource(AvailabilityUnknownError("down"))),
        ]
    )

    with pytest.raises(AvailabilityDeferredError):
        lookup.check(_ID)


def test_without_a_connected_account_the_check_is_put_off() -> None:
    lookup = build_lookup((SourceName.APIFY,), dict, FakeBudget())

    with pytest.raises(AvailabilityDeferredError):
        lookup.check(_ID)


def test_a_replaced_key_builds_the_source_again_and_an_unchanged_one_does_not() -> None:
    built: list[str] = []

    def build(key: SecretStr, budget: CallBudget) -> FakeSource:
        built.append(key.get_secret_value())
        return FakeSource(_OPEN, _OPEN)

    keys = {"APIFY": SavedKey(SecretStr("first"), "1")}
    source = ConnectedSource(SourceEntry("APIFY", build), lambda: keys, FakeBudget())

    source.check(_ID)
    source.check(_ID)
    keys["APIFY"] = SavedKey(SecretStr("second"), "2")
    source.check(_ID)

    assert built == ["first", "second"]


class _KeyResource(CaptionSourceResource):
    def __init__(self, *answers: list[WorkerProviderKeyView] | TrellisError) -> None:
        self._answers = list(answers)

    def read_provider_keys(self) -> list[WorkerProviderKeyView]:
        answer = self._answers.pop(0)
        if isinstance(answer, TrellisError):
            raise answer
        return answer


def test_keys_are_read_again_after_a_minute_and_an_outage_keeps_the_last() -> None:
    now = [0.0]
    saved = WorkerProviderKeyView.model_validate(
        {"provider": "APIFY", "revision": "7", "key": "apify-test-key"}
    )
    keys = SavedKeys(
        _KeyResource(TrellisError("down"), [saved], TrellisError("down"), []), lambda: now[0]
    )

    with pytest.raises(AvailabilityUnknownError) as never_read:
        keys()
    assert not isinstance(never_read.value, AvailabilityDeferredError)
    assert list(keys()) == ["APIFY"]
    now[0] = 61.0
    assert list(keys()) == ["APIFY"]
    assert keys() == {}


@pytest.mark.parametrize("admission", [Admission.CAPPED, Admission.REFUSED])
def test_no_run_is_started_without_a_granted_reservation(admission: Admission) -> None:
    budget = FakeBudget(admission)
    source, asked = _source(budget=budget)

    with pytest.raises(AvailabilityUnknownError):
        source.check(_ID)
    assert asked == []
    assert budget.settled == []


@pytest.mark.parametrize(
    ("answer", "settled"),
    [
        ((201, [{"id": _ID, "isPrivate": True}]), (CallOutcome.SUCCEEDED, 1_000)),
        ((429, {}), (CallOutcome.RATE_LIMITED, 0)),
        ((402, {}), (CallOutcome.FAILED, 5_000)),
    ],
)
def test_each_run_is_reserved_and_then_settled(
    answer: tuple[int, object], settled: tuple[CallOutcome, int]
) -> None:
    budget = FakeBudget()
    source, _ = _source(answer, budget=budget)

    with contextlib.suppress(AvailabilityUnknownError):
        source.check(_ID)

    assert [(source_name, cost) for source_name, _, cost in budget.reserved] == [
        ("AVAILABILITY", 5_000)
    ]
    assert budget.settled == [settled]


def test_every_run_has_its_own_reservation_key() -> None:
    budget = FakeBudget()
    source, _ = _source((201, []), (201, [{"id": APIFY_REFERENCE_VIDEO_ID}]), budget=budget)

    source.check(_ID)

    assert len({key for _, key, _ in budget.reserved}) == 2
