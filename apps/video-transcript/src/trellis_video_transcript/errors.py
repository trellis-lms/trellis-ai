"""How a fetch can fail: settled (refused), try the next source, or retry later."""

from datetime import timedelta

from trellis_core.errors import TransientError
from trellis_video_transcript.model import FailureCode


class CaptionsRefusedError(Exception):
    """Retrying cannot help: report FAILED with ``code`` and treat the event as done."""

    def __init__(self, code: FailureCode) -> None:
        super().__init__(code.value)
        self.code = code


class UpstreamUnavailableError(TransientError):
    """Every source blocked or failed: the router raises this so the pipeline retries with backoff.

    ``code`` is what the backend is told if the retries run out.
    """

    def __init__(self, code: FailureCode, reason: str) -> None:
        super().__init__(f"{code.value}: {reason}")
        self.code = code


class SourceUnavailableError(Exception):
    """A caption source cannot answer now (quota, key, block, outage): the router tries the next one.

    Not a :class:`TransientError` on purpose: the fallback is immediate, not a pipeline retry.
    ``rest`` asks the router to leave this source alone for that long.
    """

    def __init__(self, code: FailureCode, reason: str, rest: timedelta | None = None) -> None:
        super().__init__(f"{code.value}: {reason}")
        self.code = code
        self.reason = reason
        self.rest = rest
