"""Several videos at once in the real worker, so that one slow video does not hold up the rest."""

import json
import threading
from pathlib import Path

import pytest

from tests.support import CONTRACTS_DIR
from tests.trellis_video_transcript.fakes import CAPTIONS, FakeCatalog
from trellis_core.errors import ExitCode
from trellis_events.pipeline.shutdown import ShutdownSignal
from trellis_events.runner import WorkerFileConfig, build_worker, describe_config
from trellis_video_transcript.constants import DEFAULT_CONCURRENCY
from trellis_video_transcript.model import Captions, TranscriptRequest
from trellis_video_transcript.oembed import OEmbedVideoInfo
from trellis_video_transcript.sink import SdkResultSink
from trellis_video_transcript.sources.base import SourceName
from trellis_video_transcript.sources.router import CaptionSourceRouter, RoutedSource
from trellis_video_transcript.worker import VideoTranscriptWorker

EXAMPLE = CONTRACTS_DIR / "examples" / "video.transcript.requested.v1.json"


def _envelope(directory: Path, number: int) -> str:
    envelope = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    transcript_id = str(number)
    envelope["eventId"] = f"01a1d97f-e500-7d85-a591-{number:012d}"
    envelope["aggregateId"] = transcript_id
    envelope["payload"]["transcriptId"] = transcript_id
    path = directory / f"{number}.json"
    path.write_text(json.dumps(envelope), encoding="utf-8")
    return str(path)


def _config(directory: Path, pipeline: dict[str, object], events: int = 0) -> WorkerFileConfig:
    return WorkerFileConfig.model_validate(
        {
            "pipeline": {"consumer_name": "video-transcript", **pipeline},
            "transport": {
                "type": "inmemory",
                "inputs": [_envelope(directory, number) for number in range(1, events + 1)],
            },
            "worker": {"control": "local", "restore_punctuation": False},
            "health": {"enabled": False},
        }
    )


@pytest.mark.parametrize(
    ("pipeline", "concurrency"),
    [({}, DEFAULT_CONCURRENCY), ({"concurrency": 1}, 1), ({"max_pending": 2}, 2)],
    ids=["by default", "as configured", "never above max_pending"],
)
def test_the_worker_handles_several_events_at_once_unless_told_otherwise(
    tmp_path: Path, pipeline: dict[str, object], concurrency: int
) -> None:
    plan = describe_config(_config(tmp_path, pipeline), "video-transcript")

    assert f'"concurrency": {concurrency}' in json.dumps(plan)


def test_requests_for_different_videos_are_in_progress_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    together = threading.Barrier(DEFAULT_CONCURRENCY)

    class Waiting:
        def fetch(self, request: TranscriptRequest) -> Captions:
            together.wait(5)  # breaks, and fails the event, unless the others arrive
            return CAPTIONS

        def close(self) -> None:
            pass

    router = CaptionSourceRouter(
        FakeCatalog(RoutedSource(SourceName.YOUTUBE, Waiting(), is_paid=False))
    )
    monkeypatch.setattr(
        VideoTranscriptWorker, "_router", staticmethod(lambda config, client: router)
    )
    monkeypatch.setattr(OEmbedVideoInfo, "lookup", lambda self, video_id: None)
    reported: list[str] = []
    monkeypatch.setattr(
        SdkResultSink, "send", lambda self, transcript_id, body: reported.append(transcript_id)
    )
    monkeypatch.setenv("TRELLIS_API_URL", "http://backend.example.test")
    monkeypatch.setenv("TRELLIS_STATE_DIR", str(tmp_path / "state"))

    worker = build_worker(
        "video-transcript", _config(tmp_path, {}, DEFAULT_CONCURRENCY), ShutdownSignal()
    )

    assert worker.run() is ExitCode.OK
    assert worker.pipeline.report.processed == DEFAULT_CONCURRENCY
    assert sorted(reported) == ["1", "2", "3", "4"]
