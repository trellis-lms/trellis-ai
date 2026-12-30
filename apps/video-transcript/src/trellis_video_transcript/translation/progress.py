"""The batches already translated of jobs that did not finish, so a retry does not pay for them again.

In memory only: it serves the retries and redeliveries one process sees. After a restart the whole
transcript is translated again, which the backend's limits bound.
"""

from collections import OrderedDict

from trellis_video_transcript.translation.constants import KEPT_JOBS
from trellis_video_transcript.translation.model import TranslatedBatch, TranslationJob

type Batches = dict[int, TranslatedBatch]
"""By the line a batch starts at."""


class Progress:
    def __init__(self, capacity: int = KEPT_JOBS) -> None:
        self._capacity = capacity
        self._jobs: OrderedDict[TranslationJob, Batches] = OrderedDict()

    def of(self, job: TranslationJob) -> Batches:
        batches = self._jobs.setdefault(job, {})
        self._jobs.move_to_end(job)
        while len(self._jobs) > self._capacity:
            self._jobs.popitem(last=False)
        return batches

    def forget(self, job: TranslationJob) -> None:
        self._jobs.pop(job, None)
