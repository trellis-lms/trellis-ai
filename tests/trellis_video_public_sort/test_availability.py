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

_ID = "dQw4w9WgXcQ"
_TOKEN = SecretStr("test-token")
_OPEN = Availability(Privacy.PUBLIC, True, False)


def _source(body: object, status: int = 201) -> ApifyAvailabilitySource:
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-token"
        assert "test-token" not in str(request.url)
        assert json.loads(request.content) == {"url": f"https://www.youtube.com/watch?v={_ID}"}
        return httpx.Response(status, json=body)

    return ApifyAvailabilitySource(_TOKEN, httpx.MockTransport(answer))


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (
            {"availability": "public", "playableInEmbed": True, "isAgeRestricted": False},
            _OPEN,
        ),
        (
            {"availability": "unlisted", "playableInEmbed": False, "isAgeRestricted": False},
            Availability(Privacy.UNLISTED, False, False),
        ),
        (
            {"availability": "needs_auth", "isAgeRestricted": True},
            Availability(None, None, True),
        ),
        ({"availability": "subscriber_only"}, None),
        ({}, None),
    ],
)
def test_the_answer_is_mapped_without_guessing(
    item: dict[str, object], expected: Availability | None
) -> None:
    assert _source([{"id": _ID, **item}]).check(_ID) == expected


@pytest.mark.parametrize("body", [[], [{"id": "anotherVide", "availability": "public"}]])
def test_no_item_for_the_video_is_no_answer(body: object) -> None:
    assert _source(body).check(_ID) is None


@pytest.mark.parametrize(("body", "status"), [({"error": "x"}, 402), ({"not": "a list"}, 201)])
def test_a_refusal_or_an_odd_body_is_retried(body: object, status: int) -> None:
    with pytest.raises(AvailabilityUnknownError):
        _source(body, status).check(_ID)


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
