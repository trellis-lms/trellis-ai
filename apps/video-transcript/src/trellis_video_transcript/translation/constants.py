"""Names and limits the translation worker shares between its modules."""

from enum import StrEnum
from typing import Final

WORKER_NAME: Final = "video-translation"


class LlmProvider(StrEnum):
    """The services the worker can translate with: LLM vendors, and Google Cloud Translation, which
    is billed by the character. The value is the name used in config."""

    GEMINI = "gemini"
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    GOOGLE_TRANSLATE = "google_translate"


# Cheapest first: Gemini's free tier makes it the natural default, and the others are fallbacks for
# when its quota runs out.
DEFAULT_PROVIDER_ORDER: Final = (LlmProvider.GEMINI, LlmProvider.ANTHROPIC, LlmProvider.OPENAI)

# The small, cheap tier of each vendor: enough to translate CJK subtitles into Vietnamese with the
# sentence context intact. A deployment can pick another with the worker's ``*_model`` settings.
DEFAULT_GEMINI_MODEL: Final = "gemini-3.5-flash-lite"
DEFAULT_ANTHROPIC_MODEL: Final = "claude-haiku-5-5"
DEFAULT_OPENAI_MODEL: Final = "gpt-6-luna"
DEFAULT_GOOGLE_TRANSLATE_MODEL: Final = "nmt"
GOOGLE_TRANSLATE_URL: Final = "https://translation.googleapis.com/language/translate/v2"
# What one request to Cloud Translation v2 takes.
GOOGLE_MAX_LINES_PER_REQUEST: Final = 128
GOOGLE_MAX_CHARS_PER_REQUEST: Final = 30_000
# Google answers 403 to a key that is over its rate, not only to one it does not accept.
GOOGLE_LIMIT_MARKERS: Final = (
    "rateLimitExceeded",
    "userRateLimitExceeded",
    "dailyLimitExceeded",
    "quotaExceeded",
    "RATE_LIMIT_EXCEEDED",
)
GOOGLE_NO_BILLING_MARKERS: Final = ("BILLING_DISABLED", "billingNotEnabled")
GOOGLE_KEY_REFUSED_MARKERS: Final = ("API_KEY_INVALID", "API key not valid")
GOOGLE_BAD_REQUEST_STATUS: Final = 400
# Models of this family answer function calls and structured output on Chat Completions cheapest with
# reasoning off; by default they reason, and bill it as output.
OPENAI_REASONING_OFF_PREFIX: Final = "gpt-6"

RATE_LIMIT_STATUS: Final = 429
UNKNOWN_MODEL_STATUS: Final = 404
AUTH_STATUS_CODES: Final = frozenset({401, 403})
NO_CREDIT_STATUS: Final = 402
# What the vendors put in the body of an answer whose status alone does not say it.
KEY_REFUSED_MARKERS: Final = ("API_KEY_INVALID",)
NO_CREDIT_MARKERS: Final = ("credit balance is too low", "insufficient_quota")
UNKNOWN_MODEL_MARKERS: Final = ("model_not_found",)
SERVER_ERROR_STATUS_FLOOR: Final = 500
# 503 is the common answer of a busy service; 529 is Anthropic's.
OVERLOADED_STATUS_CODES: Final = frozenset({503, 529})

# Times the model is asked to fix an answer that does not match the lines before the batch is split.
OUTPUT_RETRIES: Final = 1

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
MAX_SPLIT_DEPTH: Final = 2
# A job may ask for twice as many batches as it has, plus this many: what bounds the cost of a model
# that keeps answering wrongly.
EXTRA_CALLS_PER_JOB: Final = 4
# How long the batches of an unfinished job are kept for its next try.
KEPT_BATCHES_S: Final = 7 * 24 * 3600
PROGRESS_FILE_NAME: Final = "translation-progress.sqlite3"

# Jobs translated at once, so one long or failing job holds nobody else up.
DEFAULT_CONCURRENCY: Final = 3
# Calls to one provider at once, over all jobs.
DEFAULT_CALLS_PER_PROVIDER: Final = 6
# How long a provider that used up its tries on a batch is asked after the others.
COOL_DOWN_S: Final = 60.0
# Batches sent to a provider at once.
DEFAULT_CONCURRENT_BATCHES: Final = 3
MAX_CONCURRENT_BATCHES: Final = 8
# Waits between the tries of one batch at one provider, each moved by up to RETRY_JITTER either way.
RETRY_DELAYS_S: Final = (1.0, 2.0, 4.0, 8.0, 15.0)
RETRY_JITTER: Final = 0.2
# The longest one call may take; a batch usually takes a few seconds.
DEFAULT_CALL_TIMEOUT_S: Final = 45.0
# The shortest time a call is given; Gemini refuses a shorter deadline.
MIN_CALL_TIMEOUT_S: Final = 10.0
# A job ends after this long without a translated batch, or after this long altogether.
DEFAULT_STALL_TIMEOUT_S: Final = 90.0
DEFAULT_JOB_TIMEOUT_S: Final = 480.0
