"""Configuration of the video-transcript worker (the ``[worker]`` section of its config file)."""

from enum import StrEnum
from typing import Annotated, Self

from pydantic import Field, SecretStr, field_validator, model_validator

from trellis_core.config import ConfigModel
from trellis_video_transcript.constants import (
    DAMI_MAX_CHARGE_LIMIT_USD,
    DAMI_TIMEOUT_LIMIT_S,
    MAX_SEGMENTS_LIMIT,
)
from trellis_video_transcript.sources.base import SourceName


class ControlMode(StrEnum):
    BACKEND = "backend"
    """The order, the switches, the caps and the keys come from the backend's admin page."""
    LOCAL = "local"
    """A dry run on a developer's machine: ``sources`` and the environment's keys, and no cap."""


class VideoTranscriptConfig(ConfigModel):
    control: ControlMode = ControlMode.BACKEND
    policy_ttl_s: Annotated[float, Field(gt=0, le=60)] = 60.0
    """How long the backend's policy and keys are kept, so an admin's change applies within a
    minute."""
    sources: Annotated[tuple[SourceName, ...], Field(min_length=1)] = (
        SourceName.SUPADATA,
        SourceName.YOUTUBE,
    )
    """``control = "local"`` only: caption sources in the order they are asked. A source without its
    key is skipped at startup; supadata is asked only for requesters that cannot hear the video."""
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
    dami_price_usd: Annotated[float, Field(gt=0)] = 0.0009
    """What a delivered Dami Studio transcript costs; a success is booked at this."""

    join_sentences: bool = True
    """Join caption lines into whole sentences before reporting them; automatic captions often
    stop mid-sentence."""
    restore_punctuation: bool = True
    """Punctuate automatic tracks that have no punctuation before joining them. Needs the
    ``punctuation`` extra and ``join_sentences``; the model is prepared when the worker starts, and
    tracks fetched before it is ready go out as they are."""
    punctuation_budget_s: Annotated[float, Field(gt=0, le=60)] = 10.0
    """The longest a track may take to punctuate, its wait for the model included. One that would
    take longer, judged after each part of it, goes out as it is."""

    @field_validator("sources")
    @classmethod
    def _no_duplicate_sources(cls, value: tuple[SourceName, ...]) -> tuple[SourceName, ...]:
        if len(set(value)) != len(value):
            raise ValueError("a source is listed twice")
        return value

    @model_validator(mode="after")
    def _price_within_the_ceiling(self) -> Self:
        if self.dami_price_usd > self.dami_max_charge_usd:
            raise ValueError("dami_price_usd is above dami_max_charge_usd")
        return self
