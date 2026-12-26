"""Availability from a YouTube metadata scraper run synchronously on Apify.

One POST starts a run and returns its dataset; a private or removed video gives an empty one.
Actor input and output: https://apify.com/api-center/youtube-scraper
"""

from http import HTTPStatus
from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter, ValidationError

from trellis_sdk.generated.models.common import Privacy
from trellis_video_public_sort.availability.base import Availability, AvailabilityUnknownError
from trellis_video_public_sort.constants import (
    APIFY_BEARER_PREFIX,
    APIFY_MAX_CHARGE_USD,
    APIFY_RUN_URL,
    APIFY_TIMEOUT_S,
    WATCH_URL_TEMPLATE,
)

# The actor passes on yt-dlp's values. The others ("needs_auth", "subscriber_only",
# "premium_only") say who may watch, not how the video was published, so privacy stays unsaid.
_PRIVACY: Final[dict[str, Privacy]] = {
    "public": Privacy.PUBLIC,
    "unlisted": Privacy.UNLISTED,
    "private": Privacy.PRIVATE,
}
_OK_STATUSES: Final = frozenset({HTTPStatus.OK, HTTPStatus.CREATED})


class _Item(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    availability: str | None = None
    playable_in_embed: bool | None = Field(default=None, alias="playableInEmbed")
    is_age_restricted: bool | None = Field(default=None, alias="isAgeRestricted")


_ITEMS: Final[TypeAdapter[list[_Item]]] = TypeAdapter(list[_Item])


class ApifyAvailabilitySource:
    def __init__(self, token: SecretStr, transport: httpx.BaseTransport | None = None) -> None:
        # The token travels only in this header, never in the URL, so it cannot reach a log line.
        self._client = httpx.Client(
            timeout=APIFY_TIMEOUT_S,
            headers={"Authorization": f"{APIFY_BEARER_PREFIX} {token.get_secret_value()}"},
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def check(self, video_id: str) -> Availability | None:
        try:
            response = self._client.post(
                APIFY_RUN_URL,
                params={"maxTotalChargeUsd": APIFY_MAX_CHARGE_USD},
                json={"url": WATCH_URL_TEMPLATE.format(video_id=video_id)},
            )
        except httpx.HTTPError as exc:
            # str(exc) can quote the request URL; only the class name is safe to report.
            raise AvailabilityUnknownError(type(exc).__name__) from exc
        if response.status_code not in _OK_STATUSES:
            raise AvailabilityUnknownError(f"HTTP {response.status_code}")
        try:
            items = _ITEMS.validate_json(response.content)
        except ValidationError as exc:
            raise AvailabilityUnknownError("unexpected response shape") from exc
        item = next((item for item in items if item.id == video_id), None)
        if item is None:
            return None
        found = Availability(
            privacy=_PRIVACY.get(item.availability or ""),
            embeddable=item.playable_in_embed,
            age_restricted=item.is_age_restricted,
        )
        return None if found == Availability(None, None, None) else found
