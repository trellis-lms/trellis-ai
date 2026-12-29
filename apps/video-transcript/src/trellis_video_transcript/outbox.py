"""Fetched results waiting to reach the backend.

Fetching and reporting are separate units of work: a result is written to a small SQLite file before
it is sent, so a backend outage costs neither the event's attempts nor a second (possibly paid)
fetch. One row per transcript; the row goes away when the backend accepts it. The backend applies
only the first result of a pending transcript, so sending one twice is harmless. A result names the
request it answers, and the backend refuses one that a newer request has superseded.

A report is mostly sent from the retry thread, outside the event that produced it, so the event's
correlation id is kept in the file and bound again for each send. It has a table of its own, keyed by
event: an older worker still reads and writes ``pending_report`` in the same file, and a report
stored without an id is sent without one.
"""

import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import structlog
from pydantic import ValidationError

from trellis_core.backoff import Backoff
from trellis_core.errors import ConfigurationError, PermanentError
from trellis_core.logs import LogKeys, bound_log_context, get_logger
from trellis_sdk.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    UnauthorizedError,
    UnprocessableError,
)
from trellis_sdk.generated.models.video_transcript import RecordTranscriptResultRequest
from trellis_video_transcript.errors import InvalidResultError
from trellis_video_transcript.model import FailureCode, Outcome, TranscriptResult
from trellis_video_transcript.sink import ResultSink

_log = get_logger(__name__)

STORE_FILE_NAME: Final = "video-transcript-reports.sqlite3"
_TICK_S: Final = 1.0
_STOP_TIMEOUT_S: Final = 5.0
_STALE_RESULT_CODE: Final = "VIDEO_TRANSCRIPT_RESULT_STALE"
# What the router reports when a source that might have the captions did not answer. Such a result
# says nothing about the video, so a new request for the transcript fetches again.
_TRANSIENT_FAILURES: Final = frozenset(
    {
        FailureCode.UPSTREAM_BLOCKED,
        FailureCode.UPSTREAM_ERROR,
        FailureCode.RATE_LIMITED,
        FailureCode.TIMEOUT,
        FailureCode.INCOMPLETE,
    }
)

_SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS pending_report (
    transcript_id TEXT PRIMARY KEY,
    event_id      TEXT NOT NULL,
    body          TEXT NOT NULL,
    reusable      INTEGER NOT NULL,
    created_at    REAL NOT NULL,
    retry_since   REAL NOT NULL,
    attempts      INTEGER NOT NULL,
    next_at       REAL
)
"""
_CORRELATION_SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS report_correlation (
    event_id       TEXT PRIMARY KEY,
    correlation_id TEXT NOT NULL
)
"""


@dataclass(frozen=True)
class PendingReport:
    transcript_id: str
    event_id: str
    body: str
    reusable: bool
    """A fetch result, not a give-up: a later event for the transcript must not fetch again."""
    retry_since: float
    attempts: int
    correlation_id: str | None


@dataclass(frozen=True)
class PendingStats:
    count: int
    oldest_age_s: float


class ReportStore:
    def __init__(self, directory: Path) -> None:
        self._lock = threading.Lock()
        path = directory / STORE_FILE_NAME
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            # The file holds transcript text; SQLite gives its journal the same permissions.
            path.touch(mode=0o600)
            self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            self._db.execute(_SCHEMA)
            self._db.execute(_CORRELATION_SCHEMA)
        except (OSError, sqlite3.Error) as exc:
            raise ConfigurationError(
                f"cannot open the report store in {directory}: set TRELLIS_STATE_DIR to a writable "
                "directory"
            ) from exc

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def put(
        self,
        transcript_id: str,
        event_id: str,
        body: str,
        reusable: bool,
        now: float,
        correlation_id: str | None,
    ) -> None:
        with self._lock:
            # First, so that no report is ever due before its id is there.
            if correlation_id is not None:
                self._db.execute(
                    "INSERT OR REPLACE INTO report_correlation VALUES (?, ?)",
                    (event_id, correlation_id),
                )
            self._db.execute(
                "INSERT OR REPLACE INTO pending_report VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
                (transcript_id, event_id, body, int(reusable), now, now, now),
            )

    def get(self, transcript_id: str) -> PendingReport | None:
        with self._lock:
            row: tuple[str, str, str, int, float, int, str | None] | None = self._db.execute(
                "SELECT transcript_id, event_id, body, reusable, retry_since, attempts, "
                "correlation_id FROM pending_report LEFT JOIN report_correlation USING (event_id) "
                "WHERE transcript_id = ?",
                (transcript_id,),
            ).fetchone()
        if row is None:
            return None
        return PendingReport(row[0], row[1], row[2], bool(row[3]), row[4], row[5], row[6])

    def due(self, now: float) -> list[str]:
        with self._lock:
            rows: list[tuple[str]] = self._db.execute(
                "SELECT transcript_id FROM pending_report WHERE next_at <= ? ORDER BY next_at",
                (now,),
            ).fetchall()
        return [row[0] for row in rows]

    def schedule(self, report: PendingReport, attempts: int, next_at: float | None) -> None:
        """``next_at = None`` keeps the row but stops retrying it until it is restarted."""
        with self._lock:
            self._db.execute(
                "UPDATE pending_report SET attempts = ?, next_at = ? "
                "WHERE transcript_id = ? AND body = ?",
                (attempts, next_at, report.transcript_id, report.body),
            )

    def restart(self, now: float, transcript_id: str | None = None) -> None:
        """A fresh retry budget, due now: for one report, or for all of them."""
        with self._lock:
            self._db.execute(
                "UPDATE pending_report SET attempts = 0, retry_since = ?, next_at = ? "
                "WHERE ? IS NULL OR transcript_id = ?",
                (now, now, transcript_id, transcript_id),
            )

    def delete(self, report: PendingReport) -> None:
        # Matching the body too keeps a newer result written while this one was being sent.
        with self._lock:
            self._db.execute(
                "DELETE FROM pending_report WHERE transcript_id = ? AND body = ?",
                (report.transcript_id, report.body),
            )
            self._db.execute(
                "DELETE FROM report_correlation "
                "WHERE event_id NOT IN (SELECT event_id FROM pending_report)"
            )

    def stats(self, now: float) -> PendingStats:
        with self._lock:
            row: tuple[int, float | None] = self._db.execute(
                "SELECT COUNT(*), MIN(created_at) FROM pending_report"
            ).fetchone()
        count, oldest = row
        return PendingStats(count, max(0.0, now - oldest) if oldest is not None else 0.0)


class ReportOutbox:
    """Sends stored results, at once and then with its own backoff on a background thread."""

    def __init__(
        self,
        store: ReportStore,
        sink: ResultSink,
        backoff: Backoff,
        budget_s: float,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._store = store
        self._sink = sink
        self._backoff = backoff
        self._budget_s = budget_s
        self._clock = clock
        self._sending: set[str] = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Takes up what the last run left behind, then keeps retrying."""
        self._store.restart(self._clock())
        left = self.stats()
        if left.count:
            _log.info("pending reports found", pending=left.count, oldest_age_s=left.oldest_age_s)
        self._thread = threading.Thread(target=self._run, name="report-outbox", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(_STOP_TIMEOUT_S)
            if self._thread.is_alive():
                return  # still sending: leave the store open, the process is ending anyway
        self._store.close()

    def stats(self) -> PendingStats:
        return self._store.stats(self._clock())

    def has_result(self, transcript_id: str) -> bool:
        report = self._store.get(transcript_id)
        return report is not None and report.reusable

    def discard_superseded(self, transcript_id: str, attempt: int) -> None:
        """Drops a stored result of an earlier request: the backend would refuse it, and an old
        refusal must not stand in for a fetch with the sources as they are now."""
        report = self._store.get(transcript_id)
        if report is None:
            return
        try:
            stored = RecordTranscriptResultRequest.model_validate_json(report.body).attempt
        except ValidationError:
            stored = None
        if stored is None or stored < attempt:
            self._store.delete(report)
            _log.info("superseded report dropped", transcript_id=transcript_id, attempt=attempt)

    def submit(
        self, transcript_id: str, event_id: str, attempt: int, result: TranscriptResult
    ) -> None:
        """Stores ``result`` and tries to send it. Returns with it delivered or pending.

        Raises only when the backend rejects the report for good.
        """
        # Encoded through the generated model so the body keeps in step with the OpenAPI contract,
        # and an invalid one fails here, on the event, not later in the retry loop.
        body = _request_body(result, attempt)
        reusable = result.failure_code not in _TRANSIENT_FAILURES
        self._store.put(
            transcript_id,
            event_id,
            _encode(body),
            reusable,
            self._clock(),
            _bound_correlation_id(),
        )
        self._deliver(transcript_id)

    def resend(self, transcript_id: str) -> bool:
        """Sends the stored result of an earlier fetch, if there is one, instead of fetching."""
        if not self.has_result(transcript_id):
            return False
        self._store.restart(self._clock(), transcript_id)
        self._deliver(transcript_id)
        return True

    def flush_due(self) -> None:
        for transcript_id in self._store.due(self._clock()):
            if self._stop.is_set():
                return
            report = self._store.get(transcript_id)
            if report is None:
                continue
            # Without a stored id the context stays as it is.
            with bound_log_context(**{LogKeys.CORRELATION_ID: report.correlation_id}):
                try:
                    self._deliver(transcript_id)
                except PermanentError as exc:
                    # The event is long acknowledged, so there is no DLQ for it: a human must look.
                    _log.error(
                        "backend rejected a pending report",
                        transcript_id=transcript_id,
                        reason=type(exc).__name__,
                    )

    def _run(self) -> None:
        while not self._stop.wait(_TICK_S):
            try:
                self.flush_due()
            except Exception:  # noqa: BLE001 - the retry thread must outlive a store hiccup
                _log.exception("could not process the pending reports")

    def _deliver(self, transcript_id: str) -> None:
        with self._lock:
            if transcript_id in self._sending:
                return
            self._sending.add(transcript_id)
        try:
            self._send(transcript_id)
        finally:
            with self._lock:
                self._sending.discard(transcript_id)

    def _send(self, transcript_id: str) -> None:
        report = self._store.get(transcript_id)
        if report is None:
            return
        try:
            body = RecordTranscriptResultRequest.model_validate_json(report.body)
        except ValidationError:
            _log.error("stored report no longer fits the contract", transcript_id=transcript_id)
            self._store.delete(report)
            return
        try:
            self._sink.send(transcript_id, body)
        except (BadRequestError, UnprocessableError):
            self._store.delete(report)
            # The backend rejected the body itself: retrying the same body cannot help, and nothing
            # else would settle the row. A body-free FAILED does.
            if body.outcome.value == Outcome.READY.value:
                _log.error("result rejected by the backend, reporting FAILED instead")
                failed = TranscriptResult.failed(FailureCode.UPSTREAM_ERROR)
                self._store.put(
                    transcript_id,
                    report.event_id,
                    _encode(_request_body(failed, body.attempt)),
                    False,
                    self._clock(),
                    report.correlation_id,
                )
                self._send(transcript_id)
            raise
        except ConflictError as exc:
            if exc.code == _STALE_RESULT_CODE:
                self._store.delete(report)
                _log.info("stale report dropped", transcript_id=transcript_id)
            else:
                self._retry_later(report, exc)
        except (UnauthorizedError, ForbiddenError) as exc:
            # A rotated credential or a revoked role says nothing about the result, which may have
            # been paid for.
            self._retry_later(report, exc)
        except PermanentError:
            self._store.delete(report)
            raise
        except Exception as exc:  # noqa: BLE001 - no answer, 5xx, 429: the result is kept
            self._retry_later(report, exc)
        else:
            self._store.delete(report)
            _log.info(
                "transcript report delivered",
                transcript_id=transcript_id,
                retries=report.attempts,
            )

    def _retry_later(self, report: PendingReport, error: Exception) -> None:
        now = self._clock()
        attempts = report.attempts + 1
        exhausted = now - report.retry_since >= self._budget_s
        next_at = None if exhausted else now + self._backoff.delay(attempts - 1).total_seconds()
        self._store.schedule(report, attempts, next_at)
        stats = self.stats()
        log = _log.error if exhausted else _log.warning
        log(
            "gave up reporting until restart" if exhausted else "report pending, will retry",
            transcript_id=report.transcript_id,
            attempts=attempts,
            reason=type(error).__name__,
            pending=stats.count,
            oldest_age_s=round(stats.oldest_age_s),
        )


def _bound_correlation_id() -> str | None:
    value = structlog.contextvars.get_contextvars().get(LogKeys.CORRELATION_ID)
    return value if isinstance(value, str) else None


def _request_body(result: TranscriptResult, attempt: int) -> RecordTranscriptResultRequest:
    try:
        return RecordTranscriptResultRequest.model_validate(
            {**result.to_body(), "attempt": attempt}
        )
    except ValidationError as exc:
        # The ValidationError message quotes its input, here transcript text, so it must not be
        # chained or repeated.
        fields = ", ".join(
            ".".join(str(part) for part in error["loc"])
            for error in exc.errors(include_url=False, include_context=False, include_input=False)
        )
        raise InvalidResultError(
            f"result does not fit the contract: ValidationError at {fields}"
        ) from None


def _encode(body: RecordTranscriptResultRequest) -> str:
    return body.model_dump_json(by_alias=True, exclude_none=True)
