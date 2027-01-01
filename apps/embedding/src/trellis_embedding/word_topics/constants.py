"""The consumer's name and the measured threshold."""

from typing import Final

#: Inbox key and Kafka group id: renaming it reprocesses the whole topic.
CONSUMER_NAME: Final = "word-topics"

#: Smallest lead of the first topic over the second for a word to count as sorted; the numbers
#: behind it are in docs/tasks.
DEFAULT_NOT_CLEAR_MARGIN: Final = 0.07

MAX_SUGGESTIONS: Final = 2
