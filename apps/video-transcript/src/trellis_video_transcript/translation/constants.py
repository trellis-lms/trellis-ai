"""Names and limits the translation worker shares between its modules."""

from enum import StrEnum
from typing import Final

WORKER_NAME: Final = "video-translation"


class LlmProvider(StrEnum):
    """The LLM vendors the worker can translate with; the value is the name used in config."""

    GEMINI = "gemini"
    ANTHROPIC = "anthropic"
    OPENAI = "openai"


# Cheapest first: Gemini's free tier makes it the natural default, and the others are fallbacks for
# when its quota runs out.
DEFAULT_PROVIDER_ORDER: Final = (LlmProvider.GEMINI, LlmProvider.ANTHROPIC, LlmProvider.OPENAI)

# The small, cheap tier of each vendor: enough to translate CJK subtitles into Vietnamese with the
# sentence context intact. A deployment can pick another with the worker's ``*_model`` settings.
DEFAULT_GEMINI_MODEL: Final = "gemini-2.5-flash"
DEFAULT_ANTHROPIC_MODEL: Final = "claude-haiku-5-5"
DEFAULT_OPENAI_MODEL: Final = "gpt-5-mini"

# 402 (payment required) is how some vendors report an exhausted prepaid balance; 429 is the rate
# or quota limit. Both mean "this provider cannot serve us now, another may".
QUOTA_STATUS_CODES: Final = frozenset({402, 429})
AUTH_STATUS_CODES: Final = frozenset({401, 403})
SERVER_ERROR_STATUS_FLOOR: Final = 500

# Times the model is asked to fix an answer that does not match the lines before the batch is split.
OUTPUT_RETRIES: Final = 2

# Lines per provider call: small enough that the answer stays well under max_output_tokens, large
# enough that one 10-minute video is a handful of calls.
DEFAULT_BATCH_SIZE: Final = 40
MAX_BATCH_SIZE: Final = 200
# Words worth learning asked for with a translation: WORDS_PER_DEFAULT_BATCH for every
# DEFAULT_BATCH_SIZE lines, so a smaller (or split) batch asks for proportionally fewer.
WORDS_PER_DEFAULT_BATCH: Final = 6
# The backend's limits for a lesson word (its MAX_WORD and MAX_MEANING).
MAX_WORD_CHARS: Final = 60
MAX_MEANING_CHARS: Final = 200
# The most words the backend takes with one translation.
MAX_TRANSCRIPT_WORDS: Final = 2_000
# Source lines before a batch, sent as context only so pronouns and topics carry across batches.
CONTEXT_LINES: Final = 4
DEFAULT_MAX_OUTPUT_TOKENS: Final = 8192
# A batch whose answer cannot be matched line for line is split in halves, this many times, before
# the request is reported OUTPUT_INVALID.
MAX_SPLIT_DEPTH: Final = 3
