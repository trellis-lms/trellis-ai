"""Google Cloud Translation: one answer per line, and every character booked before it is sent."""

import json
from collections.abc import Callable

import httpx
import pytest
from pydantic import SecretStr

from trellis_video_transcript.translation.errors import (
    ProviderCapReachedError,
    ProviderQuotaError,
    ProviderRejectedError,
    ProviderUnavailableError,
    Rejection,
)
from trellis_video_transcript.translation.google import GoogleTranslator


class _Ledger:
    def __init__(self, *, room: bool = True) -> None:
        self.room = room
        self.booked: dict[str, int] = {}
        self.settled: list[int] = []
        self.released: list[int] = []

    def reserve(self, key: str, characters: int) -> bool:
        if self.room:
            self.booked[key] = characters
        return self.room

    def settle(self, key: str, characters: int) -> None:
        assert self.booked.pop(key) == characters
        self.settled.append(characters)

    def release(self, key: str) -> None:
        self.released.append(self.booked.pop(key))


def _translator(
    ledger: _Ledger, answer: Callable[[httpx.Request], httpx.Response]
) -> GoogleTranslator:
    client = httpx.Client(transport=httpx.MockTransport(answer))
    return GoogleTranslator("nmt", SecretStr("test-key"), ledger, client)


def _echo(request: httpx.Request) -> httpx.Response:
    asked = json.loads(request.content)["q"]
    return httpx.Response(
        200, json={"data": {"translations": [{"translatedText": f"t {line}"} for line in asked]}}
    )


def _translate(translator: GoogleTranslator, lines: list[str]) -> tuple[str, ...]:
    return translator.translate(
        lines, context=["before"], source_language="en", target_language="zh-Hant"
    ).texts


def test_each_line_comes_back_on_its_own_and_is_booked_in_utf16_units() -> None:
    sent: list[httpx.Request] = []
    ledger = _Ledger()

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return _echo(request)

    texts = _translate(_translator(ledger, answer), ["a b", "\U0001f600"])

    assert texts == ("t a b", "t \U0001f600")
    assert ledger.settled == [5]
    body = json.loads(sent[0].content)
    assert (body["q"], body["target"], body["format"]) == (["a b", "\U0001f600"], "zh-TW", "text")
    assert sent[0].headers["x-goog-api-key"] == "test-key"


def test_a_long_batch_is_cut_between_lines_into_requests_google_takes() -> None:
    ledger = _Ledger()

    texts = _translate(_translator(ledger, _echo), ["x"] * 200)

    assert len(texts) == 200
    assert ledger.settled == [128, 72]


def test_nothing_is_sent_past_the_months_limit() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        raise AssertionError("sent without a booking")

    with pytest.raises(ProviderCapReachedError):
        _translate(_translator(_Ledger(room=False), answer), ["hello"])


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ConnectTimeout])
def test_a_request_that_never_left_is_given_back(failure: type[httpx.TransportError]) -> None:
    ledger = _Ledger()

    def answer(request: httpx.Request) -> httpx.Response:
        raise failure("refused", request=request)

    with pytest.raises(ProviderUnavailableError):
        _translate(_translator(ledger, answer), ["hello"])

    assert (ledger.released, ledger.settled) == ([5], [])


@pytest.mark.parametrize(
    "failure", [httpx.ReadTimeout, httpx.WriteError, httpx.RemoteProtocolError]
)
def test_a_request_that_may_have_arrived_counts_as_spent(
    failure: type[httpx.TransportError],
) -> None:
    ledger = _Ledger()

    def answer(request: httpx.Request) -> httpx.Response:
        raise failure("lost", request=request)

    with pytest.raises(ProviderUnavailableError):
        _translate(_translator(ledger, answer), ["hello"])

    assert (ledger.released, ledger.settled) == ([], [5])


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (429, "", ProviderQuotaError),
        (403, "userRateLimitExceeded", ProviderQuotaError),
        (403, "BILLING_DISABLED", Rejection.NO_CREDIT),
        (400, "API key not valid", Rejection.KEY_REFUSED),
        (400, "Invalid Value", Rejection.UNSUPPORTED_REQUEST),
        (503, "", ProviderUnavailableError),
    ],
)
def test_what_google_refuses_is_told_apart(
    status: int, body: str, expected: type[Exception] | Rejection
) -> None:
    ledger = _Ledger()
    translator = _translator(ledger, lambda _: httpx.Response(status, text=body))

    with pytest.raises(Exception) as raised:  # noqa: PT011
        _translate(translator, ["hello"])

    if isinstance(expected, Rejection):
        assert isinstance(raised.value, ProviderRejectedError)
        assert raised.value.rejection is expected
    else:
        assert type(raised.value) is expected
    assert ledger.settled == [5]


def test_an_answer_with_a_line_missing_is_not_used() -> None:
    translator = _translator(
        _Ledger(), lambda _: httpx.Response(200, json={"data": {"translations": []}})
    )

    with pytest.raises(ValueError, match="one translation per line"):
        _translate(translator, ["hello"])
