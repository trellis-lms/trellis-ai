"""The instructions and the per-batch prompt sent to the model, the same for every provider."""

from collections.abc import Sequence

from trellis_video_transcript.translation.constants import MAX_MEANING_CHARS

SYSTEM_PROMPT = (
    "You translate video subtitles for language learners. Translate every numbered line from the "
    "source language into the target language (both are BCP 47 tags). Keep one translation per "
    "line with the same index: never merge, split, skip or reorder lines, even when a sentence "
    "spans several lines. Be faithful and natural, keep names, numbers and tone, and do not add "
    "notes, romanisation or explanations. Lines under 'Context' are earlier lines of the same "
    "video, given for meaning only: do not translate them."
)


# Appended only when word meanings are on, so the model is not asked (or billed) for them otherwise.
WORDS_SYSTEM_PROMPT = (
    f"{SYSTEM_PROMPT} Separately from the translations, list in 'words' a few words from the "
    "numbered lines that are worth learning for an intermediate learner, at most the number the "
    "request gives: content words or fixed phrases, never names, numbers or function words. For "
    "each, give 'word' exactly as written in its line (do not change its form), 'meaning', a short "
    "learner-friendly gloss in the target language that fits this context, at most "
    f"{MAX_MEANING_CHARS} characters, and 'line', the index of that line. Never pick words from "
    "the context lines."
)


def build_prompt(
    lines: Sequence[str],
    context: Sequence[str],
    source_language: str,
    target_language: str,
    *,
    word_limit: int = 0,
) -> str:
    parts = [f"Source language: {source_language}", f"Target language: {target_language}"]
    if word_limit:
        parts.append(f"Words to pick: at most {word_limit}")
    if context:
        parts.append("Context:")
        parts.extend(f"- {line}" for line in context)
    parts.append("Lines:")
    parts.extend(f"{index}. {line}" for index, line in enumerate(lines))
    return "\n".join(parts)
