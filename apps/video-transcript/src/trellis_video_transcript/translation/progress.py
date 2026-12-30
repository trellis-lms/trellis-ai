"""The batches already translated of jobs that did not finish, so a later try does not pay for them
again, whether it is a retry, a redelivery, a new request or a restarted worker.

Kept in a SQLite file in the worker's state directory, as the transcript worker keeps its reports.
"""

import json
import sqlite3
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Final

from trellis_core.errors import ConfigurationError
from trellis_video_transcript.translation.constants import KEPT_BATCHES_S, PROGRESS_FILE_NAME
from trellis_video_transcript.translation.model import TranslatedBatch, TranslationJob, WordMeaning

_SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS translated_batch (
    transcript_id   TEXT NOT NULL,
    source_language TEXT NOT NULL,
    target_language TEXT NOT NULL,
    fingerprint     TEXT NOT NULL,
    start           INTEGER NOT NULL,
    body            TEXT NOT NULL,
    saved_at        REAL NOT NULL,
    PRIMARY KEY (transcript_id, source_language, target_language, start)
)
"""
_LOAD: Final = """
SELECT start, body FROM translated_batch
 WHERE transcript_id = ? AND source_language = ? AND target_language = ? AND fingerprint = ?
"""
_FORGET: Final = """
DELETE FROM translated_batch
 WHERE transcript_id = ? AND source_language = ? AND target_language = ?
"""


class Batches(dict[int, TranslatedBatch]):
    """One job's batches by the line they start at; what is put in is saved."""

    def __init__(self, progress: "Progress", job: TranslationJob, fingerprint: str) -> None:
        super().__init__(progress.load(job, fingerprint))
        self._progress = progress
        self._job = job
        self._fingerprint = fingerprint

    def __setitem__(self, start: int, batch: TranslatedBatch) -> None:
        super().__setitem__(start, batch)
        self._progress.save(self._job, self._fingerprint, start, batch)


class Progress:
    def __init__(self, directory: Path | None = None) -> None:
        """Without a directory the batches live only as long as the process."""
        self._lock = threading.Lock()
        try:
            if directory is None:
                path = ":memory:"
            else:
                directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                file = directory / PROGRESS_FILE_NAME
                # The file holds transcript text; SQLite gives its journal the same permissions.
                file.touch(mode=0o600)
                path = str(file)
            self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            self._db.execute(_SCHEMA)
            self._db.execute(
                "DELETE FROM translated_batch WHERE saved_at < ?", (time.time() - KEPT_BATCHES_S,)
            )
        except (OSError, sqlite3.Error) as exc:
            raise ConfigurationError(
                f"cannot open the translation progress in {directory}: set TRELLIS_STATE_DIR to a "
                "writable directory"
            ) from exc

    def of(self, job: TranslationJob, fingerprint: str) -> Batches:
        """``fingerprint`` names the lines and the way they are cut: other batches are not theirs."""
        return Batches(self, job, fingerprint)

    def load(self, job: TranslationJob, fingerprint: str) -> dict[int, TranslatedBatch]:
        with self._lock:
            rows = self._db.execute(_LOAD, (*_key(job), fingerprint)).fetchall()
        return {start: _from_json(body) for start, body in rows}

    def save(
        self, job: TranslationJob, fingerprint: str, start: int, batch: TranslatedBatch
    ) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO translated_batch VALUES (?, ?, ?, ?, ?, ?, ?)",
                (*_key(job), fingerprint, start, json.dumps(asdict(batch)), time.time()),
            )

    def forget(self, job: TranslationJob) -> None:
        with self._lock:
            self._db.execute(_FORGET, _key(job))

    def close(self) -> None:
        with self._lock:
            self._db.close()


def _key(job: TranslationJob) -> tuple[str, str, str]:
    return str(job.transcript_id), job.source_language, job.target_language


def _from_json(body: str) -> TranslatedBatch:
    saved = json.loads(body)
    return TranslatedBatch(
        tuple(saved["texts"]), tuple(WordMeaning(**word) for word in saved["words"])
    )
