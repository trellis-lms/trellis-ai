"""The action against the contract: what is sent, when, and how backend answers are handled."""

import json
from collections.abc import Sequence

import pytest

from tests.support import CONTRACTS_DIR
from tests.trellis_transcript_readings.support import FakeSink, FakeTranscripts
from trellis_events.envelope import Envelope
from trellis_events.generated.video_transcript_readings_requested_v1 import EVENT_TYPE
from trellis_events.inbox.memory import InMemoryInboxGuard
from trellis_events.payloads.registry import default_payload_registry
from trellis_events.pipeline.model import Delivery, InboundEvent
from trellis_events.pipeline.settings import PipelineReport
from trellis_events.worker import worker_registry
from trellis_sdk.errors import (
    BadRequestError,
    NotFoundError,
    ProblemDetail,
    ServerError,
    UnprocessableError,
)
from trellis_sdk.generated.models.video_transcript import RecordReadingResultRequest
from trellis_transcript_readings import action as action_module
from trellis_transcript_readings.action import RecordReadings, body_bytes
from trellis_transcript_readings.constants import WORKER_NAME
from trellis_transcript_readings.engine import EngineRegistry, default_engine_registry
from trellis_transcript_readings.model import (
    Line,
    ReadingFailureCode,
    ReadingOutcome,
    ReadingsResult,
)

_MAX_ATTEMPTS = 3
_LINES = ("今日は晴れです", "  \n")


def _event(language: str = "ja", attempt: int = 1) -> InboundEvent:
    example = CONTRACTS_DIR / "examples" / "video.transcript.readings.requested.v1.json"
    document = json.loads(example.read_text(encoding="utf-8"))
    document["payload"]["language"] = language
    envelope = Envelope.model_validate(document)
    payload = default_payload_registry().parse(envelope)
    delivery = Delivery(b"", None, {}, EVENT_TYPE, 0, 0)
    return InboundEvent(delivery, envelope, payload, attempt=attempt)


def _action(
    transcripts: FakeTranscripts, sink: FakeSink, engines: EngineRegistry | None = None
) -> RecordReadings[object]:
    return RecordReadings(
        InMemoryInboxGuard(WORKER_NAME),
        transcripts,
        engines or default_engine_registry(),
        sink,
        PipelineReport(),
        max_attempts=_MAX_ATTEMPTS,
    )


def _error[E: (BadRequestError, UnprocessableError, ServerError, NotFoundError)](
    kind: type[E], status: int
) -> E:
    return kind(status, ProblemDetail(status=status), "PUT", "https://api.example.test")


def test_the_worker_is_registered() -> None:
    assert WORKER_NAME in {status.name for status in worker_registry().summary(load=True)}


def test_one_line_is_sent_for_each_transcript_line_in_the_contract_shape() -> None:
    sink = FakeSink()

    _action(FakeTranscripts(_LINES), sink).act(_event())

    body = sink.sent[0].to_body()
    request = RecordReadingResultRequest.model_validate(body)
    assert request.engine_version == 1
    assert request.lines is not None
    assert ["".join(piece.text for piece in line.pieces) for line in request.lines] == list(_LINES)
    assert request.lines[1].pieces[0].uncertain is None


def test_a_replayed_event_is_read_and_sent_once() -> None:
    transcripts, sink = FakeTranscripts(_LINES), FakeSink()
    action, event = _action(transcripts, sink), _event()

    action.act(event)
    action.act(event)

    assert (transcripts.reads, len(sink.sent)) == (1, 1)


def test_a_transcript_that_is_not_ready_sends_nothing() -> None:
    sink = FakeSink()

    _action(FakeTranscripts(None), sink).act(_event())

    assert sink.sent == []


@pytest.mark.parametrize(
    ("language", "lines", "code"),
    [
        ("ko", _LINES, ReadingFailureCode.ENGINE_ERROR),
        ("ja-Latn", _LINES, ReadingFailureCode.ENGINE_ERROR),
        ("zh-TW", _LINES, ReadingFailureCode.ENGINE_ERROR),
        ("zh", ("我們的學校", "請開門"), ReadingFailureCode.UNSUPPORTED_SCRIPT),
    ],
)
def test_what_cannot_be_read_is_reported_as_failed(
    language: str, lines: tuple[str, ...], code: ReadingFailureCode
) -> None:
    sink = FakeSink()

    _action(FakeTranscripts(lines), sink).act(_event(language))

    assert sink.sent == [ReadingsResult.failed(code)]
    assert sink.sent[0].to_body() == {"outcome": "FAILED", "failureCode": code.value}


def test_an_engine_that_breaks_is_reported_as_failed() -> None:
    class Broken:
        def read(self, texts: Sequence[str]) -> tuple[Line, ...]:
            raise ValueError("broken")

    sink = FakeSink()
    engines = EngineRegistry(japanese=Broken, simplified_chinese=Broken)

    _action(FakeTranscripts(_LINES), sink, engines).act(_event())

    assert sink.sent == [ReadingsResult.failed(ReadingFailureCode.ENGINE_ERROR)]


def test_a_result_over_the_size_limit_is_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    sink = FakeSink()
    monkeypatch.setattr(action_module, "MAX_BODY_BYTES", 10)

    _action(FakeTranscripts(_LINES), sink).act(_event())

    assert sink.sent == [ReadingsResult.failed(ReadingFailureCode.OUTPUT_INVALID)]


def test_the_size_is_counted_in_bytes() -> None:
    assert body_bytes(ReadingsResult.failed(ReadingFailureCode.OUTPUT_INVALID)) == len(
        '{"outcome":"FAILED","failureCode":"OUTPUT_INVALID"}'
    )


@pytest.mark.parametrize(
    "rejection", [_error(BadRequestError, 400), _error(UnprocessableError, 422)]
)
def test_a_rejected_body_settles_the_request_as_failed(
    rejection: BadRequestError | UnprocessableError,
) -> None:
    sink = FakeSink(rejection)

    with pytest.raises(type(rejection)):
        _action(FakeTranscripts(_LINES), sink).act(_event())

    assert sink.sent == [ReadingsResult.failed(ReadingFailureCode.OUTPUT_INVALID)]


def test_another_client_error_is_left_to_the_dead_letter_queue() -> None:
    sink = FakeSink(_error(NotFoundError, 404))

    with pytest.raises(NotFoundError):
        _action(FakeTranscripts(_LINES), sink).act(_event())

    assert sink.sent == []


def test_a_server_error_is_retried_and_reported_on_the_last_attempt() -> None:
    sink = FakeSink(_error(ServerError, 503), _error(ServerError, 503))
    action = _action(FakeTranscripts(_LINES), sink)

    with pytest.raises(ServerError):
        action.act(_event(attempt=1))
    assert sink.sent == []

    with pytest.raises(ServerError):
        action.act(_event(attempt=_MAX_ATTEMPTS))
    assert sink.sent == [ReadingsResult.failed(ReadingFailureCode.ENGINE_ERROR)]


def test_a_retry_after_a_server_error_sends_the_readings() -> None:
    sink = FakeSink(_error(ServerError, 500))
    action = _action(FakeTranscripts(_LINES), sink)

    with pytest.raises(ServerError):
        action.act(_event(attempt=1))
    action.act(_event(attempt=2))

    assert [result.outcome for result in sink.sent] == [ReadingOutcome.READY]
