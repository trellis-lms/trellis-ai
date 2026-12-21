"""Configuration of the video-transcript worker (the ``[worker]`` section of its config file)."""

from typing import Annotated

from pydantic import Field, SecretStr, field_validator

from trellis_core.config import ConfigModel
from trellis_video_transcript.constants import (
    DAMI_MAX_CHARGE_LIMIT_USD,
    DAMI_TIMEOUT_LIMIT_S,
    MAX_SEGMENTS_LIMIT,
)
from trellis_video_transcript.sources.base import SourceName


class VideoTranscriptConfig(ConfigModel):
    sources: Annotated[tuple[SourceName, ...], Field(min_length=1)] = (
        SourceName.SUPADATA,
        SourceName.YOUTUBE,
    )
    """Caption sources in the order they are asked. A source without its key is skipped at startup;
    supadata is asked only for requesters that cannot hear the video themselves."""
    proxy_url: SecretStr | None = None
    """Optional HTTP(S) proxy for every call to YouTube (a residential proxy once deployed). It
    usually carries credentials, hence a secret."""
    request_timeout_s: Annotated[float, Field(gt=0, le=120)] = 15.0
    """Per-request timeout for YouTube and oEmbed; the caption library has none of its own."""
    max_segments: Annotated[int, Field(ge=1, le=MAX_SEGMENTS_LIMIT)] = 5000
    """Longer transcripts are cut here (logged); the cap is the backend's own limit."""
    supadata_job_timeout_s: Annotated[float, Field(gt=0, le=600)] = 90.0
    """How long to wait for an asynchronous hosted-caption job (videos over 20 minutes) before
    falling back to YouTube."""
    dami_timeout_s: Annotated[int, Field(ge=1, le=DAMI_TIMEOUT_LIMIT_S)] = 120
    """How long Dami Studio's run may take; Apify's synchronous endpoint stops at 300 s."""
    dami_max_charge_usd: Annotated[float, Field(gt=0, le=DAMI_MAX_CHARGE_LIMIT_USD)] = 0.002
    """The most one Dami Studio call may charge (sent as ``maxTotalChargeUsd``)."""

    @field_validator("sources")
    @classmethod
    def _no_duplicate_sources(cls, value: tuple[SourceName, ...]) -> tuple[SourceName, ...]:
        if len(set(value)) != len(value):
            raise ValueError("a source is listed twice")
        return value
