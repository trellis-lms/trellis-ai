"""What the scraper says, and only that, becomes the availability; no key is needed."""

import json

import httpx
import pytest
from pydantic import SecretStr

from tests.trellis_video_public_sort.fakes import FakeSource
from trellis_core.env_vars import TrellisSettings
from trellis_sdk.generated.models.common import Privacy
from trellis_video_public_sort.availability.apify import ApifyAvailabilitySource
from trellis_video_public_sort.availability.base import (
    Availability,
    AvailabilityUnknownError,
    SourceName,
)
from trellis_video_public_sort.availability.registry import AvailabilityLookup, build_lookup
from trellis_video_public_sort.constants import APIFY_REFERENCE_VIDEO_ID

_ID = "dQw4w9WgXcQ"
_TOKEN = SecretStr("test-token")
_OPEN = Availability(Privacy.PUBLIC, True, False)


def _source(*answers: tuple[int, object]) -> tuple[ApifyAvailabilitySource, list[list[str]]]:
    asked: list[list[str]] = []
    left = iter(answers)

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-token"
        assert "test-token" not in str(request.url)
        asked.append(json.loads(request.content)["videoIds"])
        status, body = next(left)
        return httpx.Response(status, json=body)

    return ApifyAvailabilitySource(_TOKEN, httpx.MockTransport(answer)), asked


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


def test_a_source_is_built_only_with_its_key() -> None:
    with_key = build_lookup((SourceName.APIFY,), TrellisSettings(apify_token=_TOKEN))
    without = build_lookup((SourceName.APIFY,), TrellisSettings(apify_token=None))

    assert with_key.names == (SourceName.APIFY,)
    assert without.names == ()
    with pytest.raises(AvailabilityUnknownError):
        without.check(_ID)
    with_key.close()
