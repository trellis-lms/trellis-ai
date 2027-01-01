"""Names of the worker, the model it was measured with and the measured thresholds."""

from typing import Final

from trellis_sdk.generated.models.common import Level

WORKER_NAME: Final = "video-public-sort"

DEFAULT_MODEL: Final = "Qwen/Qwen3-Embedding-0.6B"
#: Pinned: the margins hold only for the weights they were measured on.
DEFAULT_MODEL_REVISION: Final = "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"
#: Smallest lead of the first answer over the second. The numbers behind these and the level
#: limits are in docs/tasks.
DEFAULT_KIND_MARGIN: Final = 0.11
DEFAULT_TOPIC_MARGIN: Final = 0.10
#: The leading answers reported with an outcome, for an admin to compare.
SCORES_REPORTED: Final = 2
#: How much of the sample the model reads; the margins were measured with this length.
CLASSIFIED_CHARS: Final = 1500
#: Shorter than this, once sound cues are removed, a track is noise or music and says nothing.
MIN_TEXT_CHARS: Final = 200

#: Only the levels the measurement supports have a limit; every other video gets no level.
ADVANCED_LEVEL: Final = Level.C1
ADVANCED_MIN_WORDS_PER_MINUTE: Final = 150.0
#: A share this low means the speech is fast but made of everyday words.
ADVANCED_MIN_RARE_SHARE: Final = 0.15
COMMON_WORDS: Final = 2000
MIN_LEVEL_WORDS: Final = 100
#: Languages the limits were measured on.
LEVEL_LANGUAGES: Final = frozenset({"en", "es", "it", "pt", "ru"})
MS_PER_MINUTE: Final = 60_000

MIN_LANGUAGE_PROBABILITY: Final = 0.99

APIFY_RUN_URL: Final = (
    "https://api.apify.com/v2/acts/thenetaji~youtube-video-details-scraper"
    "/run-sync-get-dataset-items"
)
APIFY_BEARER_PREFIX: Final = "Bearer"
#: A result is under 0.001 USD on the free plan and a call asks for two at most; this caps what one
#: call may ever cost.
APIFY_MAX_CHARGE_USD: Final = 0.005
#: Reserved against the backend's daily cap before each call: the ceiling above.
APIFY_CALL_CEILING_MICROS: Final = 5_000
#: What one returned video is settled at, the upper end of its price.
APIFY_RESULT_PRICE_MICROS: Final = 1_000
#: A run takes seconds; the margin covers the queue and a cold start.
APIFY_TIMEOUT_S: Final = 90.0
#: The first video uploaded to YouTube, public since 2005.
APIFY_REFERENCE_VIDEO_ID: Final = "jNQXAC9IVRw"

#: How long the connected accounts are used before they are read again.
KEY_TTL_S: Final = 60.0
