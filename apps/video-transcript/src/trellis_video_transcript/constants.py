"""Names this worker shares between its modules."""

from typing import Final

WORKER_NAME: Final = "video-transcript"
# Events handled at once unless the config file says otherwise.
DEFAULT_CONCURRENCY: Final = 4

OEMBED_URL: Final = "https://www.youtube.com/oembed"
WATCH_URL_TEMPLATE: Final = "https://www.youtube.com/watch?v={video_id}"

MS_PER_SECOND: Final = 1000

# Hosted caption service (Supadata, https://docs.supadata.ai/get-transcript).
SUPADATA_TRANSCRIPT_URL: Final = "https://api.supadata.ai/v1/transcript"
SUPADATA_JOB_URL_TEMPLATE: Final = "https://api.supadata.ai/v1/transcript/{job_id}"
SUPADATA_KEY_HEADER: Final = "x-api-key"
# "native" returns existing captions only; "generate" would spend credits on AI speech-to-text.
SUPADATA_MODE: Final = "native"
# The answer does not say how a track was made, but its timing does: YouTube's automatic captions
# roll, so a line is still on screen when the next starts, while uploaded lines follow in turn.
# Measured: 79-100% of lines overlap in automatic tracks, 0-1% in uploaded ones. Between the two
# shares the kind stays unknown.
SUPADATA_AUTOMATIC_MIN_OVERLAP_SHARE: Final = 0.70
SUPADATA_UPLOADED_MAX_OVERLAP_SHARE: Final = 0.05
# The docs recommend polling an asynchronous job (videos over 20 minutes) about once a second.
SUPADATA_POLL_INTERVAL_S: Final = 1.0

# Dami Studio's YouTube transcript scraper on Apify. The synchronous endpoint answers 408 when the
# run outlives ``timeout``, and Apify cuts every synchronous call at 300 s.
DAMI_RUN_URL: Final = (
    "https://api.apify.com/v2/acts/dami_studio~youtube-transcript-bulk-scraper/"
    "run-sync-get-dataset-items"
)
DAMI_TIMEOUT_LIMIT_S: Final = 300
DAMI_MAX_CHARGE_LIMIT_USD: Final = 0.05
# Read timeout margin over the run timeout, so Apify's own 408 arrives before httpx gives up.
DAMI_READ_MARGIN_S: Final = 10
DAMI_TRANSCRIPT_RECORD: Final = "transcript"
DAMI_DIAGNOSTIC_RECORD: Final = "diagnostic"
DAMI_BEARER_PREFIX: Final = "Bearer"

# Substrings of VideoUnplayable.reason that mean "an account is needed" rather than "gone".
LOGIN_REASON_MARKERS: Final = ("sign in", "log in", "login", "age")

# Limits of the backend's result validator (RecordTranscriptResultValidator); a READY body that
# exceeds one is rejected with 422, so the worker stays inside them.
MAX_SEGMENTS_LIMIT: Final = 10_000
MAX_SEGMENT_TEXT_CHARS: Final = 1_000
MAX_TOTAL_TEXT_CHARS: Final = 1_000_000
MAX_TIMELINE_MS: Final = 24 * 60 * 60 * 1000
MAX_TITLE_CHARS: Final = 500
MAX_CHANNEL_CHARS: Final = 300

# Joining caption lines into whole sentences: a learner practises one segment as one sentence.
# These languages are written without spaces between words, so length is counted in characters.
UNSPACED_LANGUAGES: Final = frozenset({"zh", "ja"})
SENTENCE_END_MARKS: Final = ".!?\u2026\u3002\uff01\uff1f"
# Full-width marks end a sentence even with no space after them; the others need one, or a
# decimal such as 3.5 would count.
FULL_WIDTH_END_MARKS: Final = "\u3002\uff01\uff1f"
SENTENCE_CLOSERS: Final = "\"'\u201d\u2019\u00bb)\u300d\u300f"
JOIN_PAUSE_MS: Final = 800
# A joined segment stops where the next one starts, so that playing it does not run into the next
# sentence; this much of it is kept even when the next one starts sooner.
JOIN_MIN_SEGMENT_MS: Final = 300
# Automatic lines stay on screen into the next one, so their silences show in no gap. In a track
# without punctuation, a line is taken to be spoken at the track's median pace and the rest of the
# time to the next line counts as a pause. A punctuated track does not need the guess, and measured
# worse with it.
JOIN_ESTIMATED_PAUSE_MS: Final = 500
# Forced cuts, for a track without punctuation.
JOIN_MAX_WORDS: Final = 20
JOIN_MAX_UNSPACED_CHARS: Final = 40
JOIN_MAX_DURATION_MS: Final = 10_000
# A punctuated track gets more room, so that a long sentence is not cut early.
JOIN_MAX_WORDS_PUNCTUATED: Final = 30
JOIN_MAX_UNSPACED_CHARS_PUNCTUATED: Final = 60
JOIN_MAX_DURATION_MS_PUNCTUATED: Final = 15_000
# A track counts as punctuated with at least one sentence end per this much text on average.
PUNCTUATED_WORDS_PER_END: Final = 40
PUNCTUATED_UNSPACED_CHARS_PER_END: Final = 80

# Restoring punctuation in tracks that have none, before the lines are joined.
PUNCTUATION_MODEL: Final = "1-800-BAD-CODE/punct_cap_seg_47_language"
# Pinned: the graph, the tokenizer and the label list have to stay in step.
PUNCTUATION_MODEL_REVISION: Final = "1b9d51fc7989ebc61e844d407d9dadd08ff4ba28"
PUNCTUATION_GRAPH_FILE: Final = "punct_cap_seg_47lang.onnx"
PUNCTUATION_TOKENIZER_FILE: Final = "spe_unigram_64k_lowercase_47lang.model"
PUNCTUATION_CONFIG_FILE: Final = "config.yaml"
# Read by ONNX Runtime itself: "1" keeps it from sending telemetry to its vendor.
RUNTIME_TELEMETRY_OFF_VARIABLE: Final = "ORT_DISABLE_TELEMETRY"
# Labels of the model that put no character into the text.
PUNCTUATION_NO_MARK_LABELS: Final = frozenset({"<NULL>", "<ACRONYM>"})
# The wait before the model is prepared again after a failure; it doubles up to the second value.
PUNCTUATION_RETRY_FIRST_S: Final = 60.0
PUNCTUATION_RETRY_MAX_S: Final = 3600.0
# Long enough to fill a window, so the warm-up run is as large as a real one.
PUNCTUATION_WARM_UP_TEXT: Final = "the model is ready to work " * 100
# Subwords shared by two neighbouring windows of a long track.
PUNCTUATION_WINDOW_OVERLAP: Final = 32
# The languages the model was trained on; a track in another one is left as it is.
PUNCTUATION_LANGUAGES: Final = frozenset(
    {
        "af",
        "am",
        "ar",
        "bg",
        "bn",
        "de",
        "el",
        "en",
        "es",
        "et",
        "fa",
        "fi",
        "fr",
        "gu",
        "hi",
        "hr",
        "hu",
        "id",
        "is",
        "it",
        "ja",
        "kk",
        "kn",
        "ko",
        "ky",
        "lt",
        "lv",
        "mk",
        "ml",
        "mr",
        "nl",
        "or",
        "pa",
        "pl",
        "ps",
        "pt",
        "ro",
        "ru",
        "rw",
        "so",
        "sr",
        "sw",
        "ta",
        "te",
        "tr",
        "uk",
        "zh",
    }
)
