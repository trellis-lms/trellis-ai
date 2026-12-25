"""Configuration of the video-translation worker (the ``[worker]`` section of its config file)."""

from typing import Annotated

from pydantic import Field

from trellis_core.config import ConfigModel
from trellis_video_transcript.translation.constants import (
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_BATCH_SIZE,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_MAX_OUTPUT_TOKENS,
    DEFAULT_OPENAI_MODEL,
    DEFAULT_PROVIDER_ORDER,
    MAX_BATCH_SIZE,
    LlmProvider,
)


class VideoTranslationConfig(ConfigModel):
    providers: Annotated[list[LlmProvider], Field(min_length=1)] = Field(
        default_factory=lambda: list(DEFAULT_PROVIDER_ORDER)
    )
    """Order of preference. The first provider whose API key is set translates; the next ones take
    over when it reports a quota or rate limit. Keys come from ``TRELLIS_GEMINI_API_KEY``,
    ``TRELLIS_ANTHROPIC_API_KEY`` and ``TRELLIS_OPENAI_API_KEY``, never from here."""
    gemini_model: str = DEFAULT_GEMINI_MODEL
    anthropic_model: str = DEFAULT_ANTHROPIC_MODEL
    openai_model: str = DEFAULT_OPENAI_MODEL
    batch_size: Annotated[int, Field(ge=1, le=MAX_BATCH_SIZE)] = DEFAULT_BATCH_SIZE
    """Transcript lines translated per provider call."""
    word_meanings: bool = False
    """Also ask for the meanings of words worth learning and report them with the translation. Off
    until the backend reads the ``words`` field of a translation result."""
    max_output_tokens: Annotated[int, Field(ge=256, le=64_000)] = DEFAULT_MAX_OUTPUT_TOKENS
    request_timeout_s: Annotated[float, Field(gt=0, le=600)] = 120.0
    """Per-call timeout of the provider; a timeout is retried by the pipeline."""

    def model_for(self, provider: LlmProvider) -> str:
        match provider:
            case LlmProvider.GEMINI:
                return self.gemini_model
            case LlmProvider.ANTHROPIC:
                return self.anthropic_model
            case LlmProvider.OPENAI:
                return self.openai_model
