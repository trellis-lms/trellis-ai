"""How a translation can fail, in the ways the pipeline cares about."""

from enum import StrEnum

from trellis_core.errors import TransientError
from trellis_video_transcript.translation.model import TranslationFailureCode


class TranslationRefusedError(Exception):
    """Retrying now cannot help (bad key, refused content): report FAILED with ``code``."""

    def __init__(self, code: TranslationFailureCode, reason: str) -> None:
        super().__init__(f"{code.value}: {reason}")
        self.code = code


class ProviderLimit(StrEnum):
    """Why a provider does not answer for now; mirror of the backend's ``TranslationProviderLimit``."""

    RATE_LIMIT = "RATE_LIMIT"
    NO_CREDIT = "NO_CREDIT"
    OVERLOADED = "OVERLOADED"


class ProviderUnavailableError(TransientError):
    """The provider is overloaded, rate limited or unreachable: the batch is tried again."""

    limit: ProviderLimit | None = None
    """What the admin is told about the provider; None when nothing says why."""

    def __init__(
        self,
        reason: str,
        *,
        retry_after_s: float | None = None,
        limit: ProviderLimit | None = None,
    ) -> None:
        super().__init__(reason)
        self.retry_after_s = retry_after_s
        """What the provider asked to be left alone for, when it said."""
        if limit is not None:
            self.limit = limit


class ProviderQuotaError(ProviderUnavailableError):
    """The provider's rate or quota limit is reached: the next provider may still answer."""

    limit = ProviderLimit.RATE_LIMIT


class ProviderCapReachedError(ProviderUnavailableError):
    """This month's character limit would be passed, so nothing was sent: the next provider is asked."""


class Rejection(StrEnum):
    KEY_REFUSED = "KEY_REFUSED"
    NO_CREDIT = "NO_CREDIT"
    UNKNOWN_MODEL = "UNKNOWN_MODEL"
    UNSUPPORTED_REQUEST = "UNSUPPORTED_REQUEST"


class ProviderRejectedError(TranslationRefusedError):
    """This provider will not answer however often it is asked; another may."""

    def __init__(self, rejection: Rejection, reason: str) -> None:
        code = (
            TranslationFailureCode.NOT_CONFIGURED
            if rejection is Rejection.KEY_REFUSED
            else TranslationFailureCode.UPSTREAM_ERROR
        )
        super().__init__(code, f"{rejection.value}, {reason}")
        self.rejection = rejection
