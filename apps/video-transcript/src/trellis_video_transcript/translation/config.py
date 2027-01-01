"""Configuration of the video-translation worker (the ``[worker]`` section of its config file)."""

from typing import Annotated

from pydantic import Field

from trellis_core.config import ConfigModel
from trellis_video_transcript.config import ControlMode
from trellis_video_transcript.translation.constants import (
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_BATCH_SIZE,
    DEFAULT_CALL_TIMEOUT_S,
    DEFAULT_CALLS_PER_PROVIDER,
    DEFAULT_CONCURRENT_BATCHES,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_GOOGLE_TRANSLATE_MODEL,
    DEFAULT_JOB_TIMEOUT_S,
    DEFAULT_MAX_OUTPUT_TOKENS,
    DEFAULT_OPENAI_MODEL,
    DEFAULT_PROVIDER_ORDER,
    DEFAULT_STALL_TIMEOUT_S,
    MAX_BATCH_SIZE,
    MAX_CONCURRENT_BATCHES,
    LlmProvider,
)


class VideoTranslationConfig(ConfigModel):
    control: ControlMode = ControlMode.BACKEND
    """``backend``: the providers, their order, models and keys come from the backend's admin page,
    asked for at every job. ``local`` is a dry run on a developer's machine with the settings below
    and the environment's keys."""
    providers: Annotated[list[LlmProvider], Field(min_length=1)] = Field(
        default_factory=lambda: list(DEFAULT_PROVIDER_ORDER)
    )
    """``control = "local"`` only, as are the models: order of preference. The first provider whose
    API key is set translates; the next ones take over when it cannot. Keys come from
    ``TRELLIS_GEMINI_API_KEY``, ``TRELLIS_ANTHROPIC_API_KEY`` and ``TRELLIS_OPENAI_API_KEY``, never
    from here."""
    gemini_model: str = DEFAULT_GEMINI_MODEL
    anthropic_model: str = DEFAULT_ANTHROPIC_MODEL
    openai_model: str = DEFAULT_OPENAI_MODEL
    batch_size: Annotated[int, Field(ge=1, le=MAX_BATCH_SIZE)] = DEFAULT_BATCH_SIZE
    """Transcript lines translated per provider call."""
    word_meanings: bool = True
    """Also ask for the meanings of words worth learning and report them with the translation."""
    max_output_tokens: Annotated[int, Field(ge=256, le=64_000)] = DEFAULT_MAX_OUTPUT_TOKENS
    concurrent_batches: Annotated[int, Field(ge=1, le=MAX_CONCURRENT_BATCHES)] = (
        DEFAULT_CONCURRENT_BATCHES
    )
    """Batches of one job sent at once; one at a time once a provider answers with a limit. Jobs
    handled at once are the pipeline's ``concurrency`` (3 unless set)."""
    max_calls_per_provider: Annotated[int, Field(ge=1, le=64)] = DEFAULT_CALLS_PER_PROVIDER
    """Calls to one provider at once, over all jobs."""
    request_timeout_s: Annotated[float, Field(gt=0, le=600)] = DEFAULT_CALL_TIMEOUT_S
    """Longest one call to a provider may take; a batch that fails or times out is tried again."""
    stall_timeout_s: Annotated[float, Field(gt=0, le=600)] = DEFAULT_STALL_TIMEOUT_S
    """A job ends FAILED after this long without a translated batch. The providers share it, so a
    hanging one leaves time for the next."""
    job_timeout_s: Annotated[float, Field(gt=0, le=3600)] = DEFAULT_JOB_TIMEOUT_S
    """A job ends FAILED after this long altogether. The Kafka max poll interval must be longer, and
    the backend's pending timeout too."""

    def model_for(self, provider: LlmProvider) -> str:
        match provider:
            case LlmProvider.GEMINI:
                return self.gemini_model
            case LlmProvider.ANTHROPIC:
                return self.anthropic_model
            case LlmProvider.OPENAI:
                return self.openai_model
            case LlmProvider.GOOGLE_TRANSLATE:
                return DEFAULT_GOOGLE_TRANSLATE_MODEL
