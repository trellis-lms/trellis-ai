"""Configuration of the embedding worker (the ``[worker]`` section of its config file)."""

from typing import Annotated

from pydantic import Field, field_validator

from trellis_core.config import ConfigModel
from trellis_embedding.constants import DEFAULT_MODEL, DEFAULT_MODEL_REVISION
from trellis_embedding.video_public_sort.availability.base import SourceName
from trellis_embedding.video_public_sort.constants import (
    DEFAULT_KIND_MARGIN,
    DEFAULT_TOPIC_MARGIN,
)
from trellis_embedding.word_topics.constants import DEFAULT_NOT_CLEAR_MARGIN


class EmbeddingConfig(ConfigModel):
    model: str = Field(default=DEFAULT_MODEL, min_length=1)
    #: Set it together with ``model``; a changed model needs its own margins.
    model_revision: str = Field(default=DEFAULT_MODEL_REVISION, min_length=1)
    #: Words: smallest lead of the first topic over the second.
    not_clear_margin: float = Field(default=DEFAULT_NOT_CLEAR_MARGIN, ge=0, lt=1)
    #: Videos: the same for the kind and for the topic.
    kind_margin: float = Field(default=DEFAULT_KIND_MARGIN, ge=0, lt=1)
    topic_margin: float = Field(default=DEFAULT_TOPIC_MARGIN, ge=0, lt=1)
    #: Asked in this order about videos whose availability is unknown. Each pays with the account
    #: connected on the admin page.
    sources: Annotated[tuple[SourceName, ...], Field(min_length=1)] = (SourceName.APIFY,)

    @field_validator("sources")
    @classmethod
    def _no_duplicate_sources(cls, value: tuple[SourceName, ...]) -> tuple[SourceName, ...]:
        if len(set(value)) != len(value):
            raise ValueError("a source is listed twice")
        return value
