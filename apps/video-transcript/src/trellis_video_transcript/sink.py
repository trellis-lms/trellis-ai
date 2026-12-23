"""Delivery of the result to the backend through the generated SDK resource."""

from typing import Protocol

from trellis_sdk.generated.models.video_transcript import RecordTranscriptResultRequest
from trellis_sdk.generated.resources.video_transcript import VideoTranscriptResource


class ResultSink(Protocol):
    def send(self, transcript_id: str, body: RecordTranscriptResultRequest) -> None:
        """Idempotent on the backend: a result for a finished transcript is accepted, not applied."""
        ...


class SdkResultSink:
    def __init__(self, resource: VideoTranscriptResource) -> None:
        self._resource = resource

    def send(self, transcript_id: str, body: RecordTranscriptResultRequest) -> None:
        self._resource.record_result(transcript_id, body)
