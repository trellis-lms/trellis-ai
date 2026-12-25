"""Names of the worker and the model it was measured with."""

from typing import Final

WORKER_NAME: Final = "word-topics"

DEFAULT_MODEL: Final = "Qwen/Qwen3-Embedding-0.6B"
#: Pinned: the threshold holds only for the weights it was measured on.
DEFAULT_MODEL_REVISION: Final = "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"
#: Smallest lead of the first topic over the second for a word to count as sorted; the numbers
#: behind it are in docs/tasks.
DEFAULT_NOT_CLEAR_MARGIN: Final = 0.07

MAX_SUGGESTIONS: Final = 2
