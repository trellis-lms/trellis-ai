"""Configuration of the transcript-readings worker (the ``[worker]`` section of its config file).

There is nothing to set: how words are read is part of the code, and a change to it is a new
engine version.
"""

from trellis_core.config import ConfigModel


class TranscriptReadingsConfig(ConfigModel):
    pass
