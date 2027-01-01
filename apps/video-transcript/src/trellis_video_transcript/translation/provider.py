"""The seam between the worker and whatever translates text."""

from collections.abc import Sequence
from typing import Protocol

from pydantic_ai.usage import RunUsage

from trellis_video_transcript.translation.constants import LlmProvider
from trellis_video_transcript.translation.model import TranslatedBatch


class ProviderTranslator(Protocol):
    """One provider's translator, as the failover uses it."""

    provider: LlmProvider
    model_name: str

    def translate(
        self,
        lines: Sequence[str],
        *,
        context: Sequence[str],
        source_language: str,
        target_language: str,
        timeout_s: float | None = None,
    ) -> TranslatedBatch: ...

    def take_usage(self) -> RunUsage:
        """The tokens used since the last call; none for a provider billed otherwise."""
        ...

    def close(self) -> None: ...


class Translator(Protocol):
    def translate(
        self,
        lines: Sequence[str],
        *,
        context: Sequence[str],
        source_language: str,
        target_language: str,
    ) -> TranslatedBatch:
        """One translation per line, in order, plus any words worth learning from those lines.

        ``context`` holds the source lines just before ``lines``, for meaning only; they are not
        translated. Raises ``ProviderUnavailableError`` (try again; ``ProviderQuotaError`` for a limit),
        ``TranslationRefusedError`` (report and stop) or ``ValueError`` when the answer does not match the lines.
        """
        ...

    def close(self) -> None:
        """Release the provider clients."""
        ...
