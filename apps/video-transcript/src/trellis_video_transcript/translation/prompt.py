"""The instructions and the per-batch prompt sent to the model, the same for every provider."""

from collections.abc import Sequence

SYSTEM_PROMPT = (
    "You translate video subtitles for language learners. Translate every numbered line from the "
    "source language into the target language (both are BCP 47 tags). Keep one translation per "
    "line with the same index: never merge, split, skip or reorder lines, even when a sentence "
    "spans several lines. Be faithful and natural, keep names, numbers and tone, and do not add "
    "notes, romanisation or explanations. Lines under 'Context' are earlier lines of the same "
    "video, given for meaning only: do not translate them."
)


def build_prompt(
    lines: Sequence[str], context: Sequence[str], source_language: str, target_language: str
) -> str:
    parts = [f"Source language: {source_language}", f"Target language: {target_language}"]
    if context:
        parts.append("Context:")
        parts.extend(f"- {line}" for line in context)
    parts.append("Lines:")
    parts.extend(f"{index}. {line}" for index, line in enumerate(lines))
    return "\n".join(parts)
