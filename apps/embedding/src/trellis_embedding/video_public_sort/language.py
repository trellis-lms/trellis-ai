"""Which language a transcript is written in."""

from typing import Protocol

from py3langid.langid import MODEL_FILE, LanguageIdentifier

from trellis_embedding.video_public_sort.constants import MIN_LANGUAGE_PROBABILITY, MIN_TEXT_CHARS
from trellis_embedding.video_public_sort.text import spoken_text


class LanguageDetector(Protocol):
    def detect(self, text: str) -> str | None:
        """The base language subtag, or ``None`` when unsure."""
        ...


class LangidDetector:
    def __init__(self) -> None:
        self._identifier = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)

    def detect(self, text: str) -> str | None:
        said = spoken_text(text)
        if len(said) < MIN_TEXT_CHARS:
            return None
        language, probability = self._identifier.classify(said)
        return str(language) if probability >= MIN_LANGUAGE_PROBABILITY else None
