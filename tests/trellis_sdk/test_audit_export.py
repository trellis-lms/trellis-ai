"""The generated audit download must decode text CSV rather than assume a JSON body."""

import httpx
import pytest

from trellis_sdk.errors import UnprocessableError
from trellis_sdk.generated.resources.audit_event import AuditEventResource
from trellis_sdk.http import HttpClientConfig, TrellisHttpClient


def test_export_returns_csv_text_and_forwards_filters() -> None:
    csv = 'id,action\r\n"1","course.created"\r\n'
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=csv, headers={"Content-Type": "text/csv;charset=UTF-8"})

    config = HttpClientConfig.model_validate({"base_url": "https://api.example.test"})
    http = TrellisHttpClient(config, None, transport=httpx.MockTransport(handler))
    try:
        result = AuditEventResource(http).export(
            action="course.created", correlation_id="request-1"
        )
    finally:
        http.close()

    assert result == csv
    assert seen[0].url.path == "/api/platform/audit-events/export"
    assert seen[0].url.params["action"] == "course.created"
    assert seen[0].url.params["correlationId"] == "request-1"


def test_existing_search_method_stays_compatible() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/platform/audit-events"
        assert request.url.params["action"] == "course.created"
        return httpx.Response(200, json={"items": [], "hasNext": False})

    config = HttpClientConfig.model_validate({"base_url": "https://api.example.test"})
    http = TrellisHttpClient(config, None, transport=httpx.MockTransport(handler))
    try:
        page = AuditEventResource(http).search(action="course.created")
    finally:
        http.close()

    assert page.items == []
    assert page.has_next is False


def test_over_cap_export_raises_the_typed_problem_without_a_retry() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            422,
            json={"status": 422, "code": "AUDIT_EXPORT_TOO_LARGE"},
            headers={"Content-Type": "application/problem+json"},
        )

    config = HttpClientConfig.model_validate({"base_url": "https://api.example.test"})
    http = TrellisHttpClient(config, None, transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(UnprocessableError) as caught:
            AuditEventResource(http).export()
    finally:
        http.close()

    assert caught.value.code == "AUDIT_EXPORT_TOO_LARGE"
    assert calls == 1
