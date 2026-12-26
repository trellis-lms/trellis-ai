"""Names of the worker, the model it was measured with and the measured thresholds."""

from typing import Final

from trellis_sdk.generated.models.public_video import Level

WORKER_NAME: Final = "video-public-sort"

DEFAULT_MODEL: Final = "Qwen/Qwen3-Embedding-0.6B"
#: Pinned: the margins hold only for the weights they were measured on.
DEFAULT_MODEL_REVISION: Final = "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"
#: Smallest lead of the first answer over the second. The numbers behind these and the level
#: limits are in docs/tasks.
DEFAULT_KIND_MARGIN: Final = 0.11
DEFAULT_TOPIC_MARGIN: Final = 0.10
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
    "https://api.apify.com/v2/acts/api-center~youtube-scraper/run-sync-get-dataset-items"
)
APIFY_BEARER_PREFIX: Final = "Bearer"
#: A run is a start fee of 0.001 USD plus the result; this caps what one call may ever cost.
APIFY_MAX_CHARGE_USD: Final = 0.005
#: The actor ends every run within a minute; the extra covers the queue and the answer.
APIFY_TIMEOUT_S: Final = 90.0
WATCH_URL_TEMPLATE: Final = "https://www.youtube.com/watch?v={video_id}"
