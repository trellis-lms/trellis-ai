"""The shared worker's name and the model its consumers were measured with."""

from typing import Final

WORKER_NAME: Final = "embedding"

DEFAULT_MODEL: Final = "Qwen/Qwen3-Embedding-0.6B"
#: Pinned: every consumer's thresholds hold only for the weights they were measured on.
DEFAULT_MODEL_REVISION: Final = "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"
