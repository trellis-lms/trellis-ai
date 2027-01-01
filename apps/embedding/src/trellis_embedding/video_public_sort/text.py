"""Caption text without what nobody said."""

import re
from typing import Final

# Sound and speaker marks: "[music]", "(laughs)", ">>", notes around lyrics.
_CUES: Final = re.compile(r"\[[^\]]*\]|\([^)]*\)|>>|\u266a|\u266b")
_SPACES: Final = re.compile(r"\s+")


def spoken_text(text: str) -> str:
    return _SPACES.sub(" ", _CUES.sub(" ", text)).strip()
