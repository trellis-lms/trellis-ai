"""The characters pypinyin is often wrong about, from a table generated from labelled sentences."""

from functools import cache
from importlib import resources
from typing import Final

TABLE: Final = "risky_characters.tsv"
_IN_PHRASE: Final = "phrase"


@cache
def risky() -> frozenset[tuple[str, bool]]:
    """(character, whether it sits in a word pypinyin knows)."""
    table = resources.files("trellis_transcript_readings.chinese") / "data" / TABLE
    rows = (
        line.split("\t")
        for line in table.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    )
    return frozenset((char, context == _IN_PHRASE) for char, context in rows)
