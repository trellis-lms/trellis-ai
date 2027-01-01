"""Availability from a YouTube metadata scraper run synchronously on Apify.

One POST starts a run and returns its dataset. The actor skips a private or removed video, and fails
a run that has nothing to save.
Actor input and output: https://apify.com/thenetaji/youtube-video-details-scraper
"""

import time
import uuid
from collections.abc import Sequence
from http import HTTPStatus
from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter, ValidationError

from trellis_embedding.video_public_sort.availability.base import (
    Availability,
    AvailabilityDeferredError,
    AvailabilityUnknownError,
)
from trellis_embedding.video_public_sort.constants import (
    APIFY_BEARER_PREFIX,
    APIFY_CALL_CEILING_MICROS,
    APIFY_MAX_CHARGE_USD,
    APIFY_REFERENCE_VIDEO_ID,
    APIFY_RESULT_PRICE_MICROS,
    APIFY_RUN_URL,
    APIFY_TIMEOUT_S,
)
from trellis_sdk.generated.models.common import Privacy
from trellis_sdk.spend import Admission, CallBudget, CallOutcome, Reservation

_OK_STATUSES: Final = frozenset({HTTPStatus.OK, HTTPStatus.CREATED})
# How the platform answers a synchronous call whose run failed.
_RUN_FAILED_STATUS: Final = HTTPStatus.BAD_REQUEST
_SPEND_SOURCE: Final = "AVAILABILITY"
_NANOS_PER_MS: Final = 1_000_000


class _Item(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    is_private: bool | None = Field(default=None, alias="isPrivate")
    is_unlisted: bool | None = Field(default=None, alias="isUnlisted")
    #: Left out for a video behind the age gate.
    playable_in_embed: bool | None = Field(default=None, alias="playableInEmbed")
    #: False is YouTube's age gate; there is no separate age field.
    is_family_safe: bool | None = Field(default=None, alias="isFamilySafe")


_ITEMS: Final[TypeAdapter[list[_Item]]] = TypeAdapter(list[_Item])


def _privacy(item: _Item) -> Privacy | None:
    if item.is_private:
        return Privacy.PRIVATE
    if item.is_private is None or item.is_unlisted is None:
        return None
    return Privacy.UNLISTED if item.is_unlisted else Privacy.PUBLIC


def _availability(item: _Item) -> Availability | None:
    found = Availability(
        privacy=_privacy(item),
        embeddable=item.playable_in_embed,
        age_restricted=None if item.is_family_safe is None else not item.is_family_safe,
    )
    return None if found == Availability(None, None, None) else found


class ApifyAvailabilitySource:
    def __init__(
        self,
        token: SecretStr,
        budget: CallBudget,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._budget = budget
        # The token travels only in this header, never in the URL, so it cannot reach a log line.
        self._client = httpx.Client(
            timeout=APIFY_TIMEOUT_S,
            headers={"Authorization": f"{APIFY_BEARER_PREFIX} {token.get_secret_value()}"},
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def check(self, video_id: str) -> Availability | None:
        items = self._run((video_id,))
        item = items.get(video_id) if items is not None else None
        if item is not None:
            return _availability(item)
        # "Skipped" and "the run broke" look alike for one video, so it is asked again beside a
        # video known to exist. Only a run that returns that one proves this one is gone.
        items = self._run((video_id, APIFY_REFERENCE_VIDEO_ID))
        if items is None or APIFY_REFERENCE_VIDEO_ID not in items:
            raise AvailabilityUnknownError("the reference video was not returned")
        item = items.get(video_id)
        if item is not None:
            return _availability(item)
        # Removed and private cannot be told apart; neither may be shown.
        return Availability(privacy=Privacy.PRIVATE, embeddable=None, age_restricted=None)

    def _run(self, video_ids: Sequence[str]) -> dict[str, _Item] | None:
        """The items by video id, or ``None`` when the run failed. Every run is reserved against
        the daily cap first, and without that none is started."""
        reservation = self._budget.reserve(
            _SPEND_SOURCE, f"availability:{uuid.uuid4().hex}", APIFY_CALL_CEILING_MICROS
        )
        if reservation.admission is Admission.CAPPED:
            raise AvailabilityDeferredError("today's spend cap is used up")
        if reservation.admission is not Admission.GRANTED:
            raise AvailabilityUnknownError("the spend could not be reserved")
        started = time.monotonic_ns()
        try:
            response = self._client.post(
                APIFY_RUN_URL,
                params={"maxTotalChargeUsd": APIFY_MAX_CHARGE_USD},
                json={"videoIds": list(video_ids)},
            )
        except httpx.HTTPError as exc:
            outcome = (
                CallOutcome.TIMEOUT
                if isinstance(exc, httpx.TimeoutException)
                else CallOutcome.FAILED
            )
            # Nobody knows what an unclear call was charged, so the reserved ceiling stays.
            self._settle(reservation, outcome, APIFY_CALL_CEILING_MICROS, started)
            # str(exc) can quote the request URL; only the class name is safe to report.
            raise AvailabilityUnknownError(type(exc).__name__) from exc
        if response.status_code == HTTPStatus.TOO_MANY_REQUESTS:
            self._settle(reservation, CallOutcome.RATE_LIMITED, 0, started)
        elif response.status_code not in _OK_STATUSES:
            self._settle(reservation, CallOutcome.FAILED, APIFY_CALL_CEILING_MICROS, started)
        if response.status_code == _RUN_FAILED_STATUS:
            return None
        if response.status_code not in _OK_STATUSES:
            raise AvailabilityUnknownError(f"HTTP {response.status_code}")
        try:
            items = _ITEMS.validate_json(response.content)
        except ValidationError as exc:
            self._settle(reservation, CallOutcome.FAILED, APIFY_CALL_CEILING_MICROS, started)
            raise AvailabilityUnknownError("unexpected response shape") from exc
        price = min(APIFY_RESULT_PRICE_MICROS * len(items), APIFY_CALL_CEILING_MICROS)
        self._settle(reservation, CallOutcome.SUCCEEDED, price, started)
        return {item.id: item for item in items}

    def _settle(
        self, reservation: Reservation, outcome: CallOutcome, cost_micros: int, started_ns: int
    ) -> None:
        duration_ms = (time.monotonic_ns() - started_ns) // _NANOS_PER_MS
        self._budget.settle(reservation, outcome, cost_micros, duration_ms)
