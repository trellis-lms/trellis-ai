"""Names and limits this worker shares between its modules."""

from typing import Final

WORKER_NAME: Final = "transcript-readings"

# Raise it whenever the same text can get different readings (rules, word lists or dictionary):
# the backend then computes stored readings again.
ENGINE_VERSION: Final = 1

# Limits of the backend: a longer reading, or a larger request body, is rejected.
MAX_READING_CHARS: Final = 200
MAX_BODY_BYTES: Final = 8 * 1024 * 1024
