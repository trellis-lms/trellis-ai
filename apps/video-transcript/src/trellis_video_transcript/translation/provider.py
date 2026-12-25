"""The seam between the worker and whatever translates text."""

from collections.abc import Sequence
from typing import Protocol

from trellis_video_transcript.translation.model import TranslatedBatch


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
        translated. Raises ``ProviderUnavailableError`` (retry; ``ProviderQuotaError`` when another provider may answer), ``TranslationRefusedError``
        (report and stop) or ``ValueError`` when the answer does not match the lines.
        """
        ...

    def close(self) -> None:
        """Release the provider clients."""
        ...
