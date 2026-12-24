"""Reading the transcript and delivering its readings through the generated SDK resource."""

from typing import Protocol

from trellis_sdk.generated.models.video_transcript import RecordReadingResultRequest
from trellis_sdk.generated.resources.video_transcript import VideoTranscriptResource
from trellis_transcript_readings.model import ReadingOutcome, ReadingsResult


class TranscriptLines(Protocol):
    def lines(self, transcript_id: str) -> tuple[str, ...] | None:
        """The text of each segment in order, or None when the transcript is not ready."""
        ...


class ReadingSink(Protocol):
    def send(self, transcript_id: str, result: ReadingsResult) -> None:
        """Idempotent on the backend: an answer for a settled request is accepted, not applied."""
        ...


class SdkTranscriptLines:
    def __init__(self, resource: VideoTranscriptResource) -> None:
        self._resource = resource

    def lines(self, transcript_id: str) -> tuple[str, ...] | None:
        view = self._resource.get_transcript(transcript_id)
        # Compared by value: the generated enum's name changes whenever the contract gains one.
        if view.status.value != ReadingOutcome.READY.value:
            return None
        return tuple(segment.text for segment in view.segments)


class SdkReadingSink:
    def __init__(self, resource: VideoTranscriptResource) -> None:
        self._resource = resource

    def send(self, transcript_id: str, result: ReadingsResult) -> None:
        # Validating through the generated model keeps the body in step with the OpenAPI contract.
        body = RecordReadingResultRequest.model_validate(result.to_body())
        self._resource.record_reading_result(transcript_id, body)
