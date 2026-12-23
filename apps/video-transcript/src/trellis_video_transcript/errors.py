"""How a fetch can fail: settled (refused), try the next source, or retry later."""

from datetime import datetime, timedelta

from trellis_core.errors import TransientError, TrellisError
from trellis_video_transcript.model import FailureCode


class CaptionsRefusedError(Exception):
    """Report FAILED with ``code`` and treat the event as done: retrying the event cannot help.

    ``code`` can be a transient one, when a source that did not answer may have the captions: the
    backend then lets a learner ask again, and nothing is paid for twice.
    """

    def __init__(self, code: FailureCode, available_languages: tuple[str, ...] = ()) -> None:
        super().__init__(code.value)
        self.code = code
        self.available_languages = available_languages
        """Languages the video does have, for ``LANGUAGE_UNAVAILABLE``."""
        self.sources_changed_at: datetime | None = None
        """``changedAt`` of the policy that was followed, set by the router."""


class UpstreamUnavailableError(TransientError):
    """Every source blocked or failed: the router raises this so the pipeline retries with backoff.

    ``code`` is what the backend is told if the retries run out.
    """

    def __init__(self, code: FailureCode, reason: str) -> None:
        super().__init__(f"{code.value}: {reason}")
        self.code = code
        self.sources_changed_at: datetime | None = None


class InvalidResultError(TrellisError):
    """A fetched result does not fit the backend contract. The message names fields, never values."""


class SourceUnavailableError(Exception):
    """A caption source cannot answer now (quota, key, block, outage): the router tries the next one.

    Not a :class:`TransientError` on purpose: the fallback is immediate, not a pipeline retry.
    ``rest`` asks the router to leave this source alone for that long.
    """

    def __init__(
        self,
        code: FailureCode,
        reason: str,
        rest: timedelta | None = None,
        *,
        key_rejected: bool = False,
    ) -> None:
        super().__init__(f"{code.value}: {reason}")
        self.code = code
        self.reason = reason
        self.rest = rest
        self.key_rejected = key_rejected
        """The provider refused the key itself, so only another key can help."""
