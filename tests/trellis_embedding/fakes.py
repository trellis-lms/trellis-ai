"""Stand-ins for the model, the word lists, the sources and the backend."""

from collections.abc import Sequence

from trellis_embedding.video_public_sort.availability.base import (
    Availability,
    AvailabilityUnknownError,
)
from trellis_embedding.video_public_sort.kinds import KIND_DESCRIPTIONS
from trellis_embedding.video_public_sort.model import SortedVideo, VideoToSort
from trellis_embedding.video_public_sort.topics import TOPIC_DESCRIPTIONS
from trellis_sdk.spend import Admission, CallBudget, CallOutcome, Reservation, SpendSource

SPOKEN = "Buongiorno a tutti e benvenuti, oggi parliamo di come si impara una lingua nuova. " * 4


def video(**changes: object) -> VideoToSort:
    fields: dict[str, object] = {
        "video_id": "dQw4w9WgXcQ",
        "language": "it",
        "manual_captions": False,
        "title": "Un titolo",
        "channel": "Un canale",
        "text": SPOKEN,
        "sample_end_ms": 60_000,
    }
    return VideoToSort(**(fields | changes))  # type: ignore[arg-type]


class FakeEmbedder:
    """Descriptions are unit vectors; a query scores each kind or topic as told."""

    def __init__(self, scores: dict[str, float] | None = None) -> None:
        self._scores = scores or {}
        self.queries: list[str] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        for descriptions in (KIND_DESCRIPTIONS, TOPIC_DESCRIPTIONS):
            if list(texts) == list(descriptions.values()):
                size = len(descriptions)
                return [[float(i == j) for j in range(size)] for i in range(size)]
        self.queries.extend(texts)
        names = KIND_DESCRIPTIONS if "kind of video" in texts[0] else TOPIC_DESCRIPTIONS
        return [[self._scores.get(name.name, 0.0) for name in names] for _ in texts]


class FakeVocabulary:
    def __init__(self, common: frozenset[str] = frozenset()) -> None:
        self._common = common

    def words(self, text: str, language: str) -> list[str]:
        return text.split()

    def common(self, language: str, count: int) -> frozenset[str]:
        return self._common


class FakeSource:
    def __init__(self, *answers: Availability | None | AvailabilityUnknownError) -> None:
        self.answers = list(answers)
        self.asked: list[str] = []

    def check(self, video_id: str) -> Availability | None:
        self.asked.append(video_id)
        answer = self.answers.pop(0)
        if isinstance(answer, AvailabilityUnknownError):
            raise answer
        return answer

    def close(self) -> None:
        pass


class FakeBudget(CallBudget):
    def __init__(self, admission: Admission = Admission.GRANTED) -> None:
        self.admission = admission
        self.reserved: list[tuple[str, str, int]] = []
        self.settled: list[tuple[CallOutcome, int]] = []

    def reserve(
        self, source: SpendSource, key: str, cost_micros: int, *, is_paid: bool = True
    ) -> Reservation:
        self.reserved.append((source, key, cost_micros))
        return Reservation(self.admission, key if self.admission is Admission.GRANTED else None)

    def settle(
        self, reservation: Reservation, outcome: CallOutcome, cost_micros: int, duration_ms: int
    ) -> None:
        self.settled.append((outcome, cost_micros))


class FakeSink:
    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.sent: list[tuple[str, SortedVideo, Availability | None]] = []
        self.checked: list[tuple[str, Availability]] = []
        self.failures: list[tuple[str, str]] = []
        self.deferred: list[str] = []

    def send(self, video_id: str, result: SortedVideo, availability: Availability | None) -> None:
        if self.errors:
            raise self.errors.pop(0)
        self.sent.append((video_id, result, availability))

    def send_failure(self, video_id: str, error_class: str) -> None:
        self.failures.append((video_id, error_class))

    def send_availability(self, video_id: str, availability: Availability) -> None:
        if self.errors:
            raise self.errors.pop(0)
        self.checked.append((video_id, availability))

    def defer_availability(self, video_id: str) -> None:
        if self.errors:
            raise self.errors.pop(0)
        self.deferred.append(video_id)
