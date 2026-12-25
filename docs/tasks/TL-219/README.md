# TL-219 — [AI] Sort saved words into the fixed review topics

Jira: [TL-219](https://tama-nguyen.atlassian.net/browse/TL-219). Status: worker and backend endpoint in review.
Repositories: trellis-ai (`apps/word-topics`), trellis-backend (event `review.word-saved` v1,
`PUT /api/review/cards/{id}/topic-result`, role `word-topic-worker`). Rules and the 18 topics:
trellis-web `docs/tasks/TL-206/word-topics.md`.

## Model and threshold (measured 2026-12-25)

`Qwen3-Embedding-0.6B` (Apache 2.0), CPU, Apple M1 Pro. A topic's score is the mean of two
similarities: word, meaning and sentence; word and meaning alone. A word is sorted when the first
topic leads the second by at least **0.07**, else it gets no topic and two suggestions.

| Set | Words | Right with no threshold | Sorted at 0.07 | Right among sorted | Words of no topic wrongly sorted |
| --- | --- | --- | --- | --- | --- |
| Written test sentences (2026-12-21 set, 11 languages) | 195 (16 of no topic) | 94.4% | 139 | 139 (100%) | 0 of 16 |
| Real captions (es, it, pt, ru) | 124 (32 of no topic, 17 either way) | 78.7% | 35 | 34 (97.1%) | 1 of 32 |
| Real captions, meaning left out | 124 | – | 31 | 27 (87.1%) | 1 of 32 |

About 0.2 s per word. For the unsorted real words that have a topic, one of the two suggestions is
right for 33 of 42. Sorted share of real words that have a topic: 33 of 75.

Also tried on the real set: the sentence only as context (the 2026-12-21 form) gets 77.3% right with
no threshold and about 90% among sorted at a similar share; `multilingual-e5-base` gets 62.7% and
its leads are too small for a threshold. So e5 is not an alternative for real captions.

Limits: one person (the implementer) picked and labelled the real words; the sentences come from 10
talk and lesson videos with human captions; no English, Vietnamese, Chinese, Japanese or Korean real
captions; the score form and the threshold were chosen on these same sets. The caption text is not
committed. Words saved without a meaning are sorted less accurately.

## Not done

Words saved before the event existed are not sorted.
