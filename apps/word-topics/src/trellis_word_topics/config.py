"""Configuration of the word-topics worker (the ``[worker]`` section of its config file)."""

from pydantic import Field

from trellis_core.config import ConfigModel
from trellis_word_topics.constants import (
    DEFAULT_MODEL,
    DEFAULT_MODEL_REVISION,
    DEFAULT_NOT_CLEAR_MARGIN,
)


class WordTopicsConfig(ConfigModel):
    model: str = Field(default=DEFAULT_MODEL, min_length=1)
    #: Set it together with ``model``; a changed model needs its own threshold.
    model_revision: str = Field(default=DEFAULT_MODEL_REVISION, min_length=1)
    not_clear_margin: float = Field(default=DEFAULT_NOT_CLEAR_MARGIN, ge=0, lt=1)
