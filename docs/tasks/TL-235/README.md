# TL-235: sorting public videos (`apps/video-public-sort`)

The worker consumes `video.public.sort-requested` v1 and answers with one
`PUT /api/videos/public/{videoId}/groups` (see below for the repeated availability check). Backend design: `docs/tasks/TL-235/README.md` in
trellis-backend. Length band and caption kind are the backend's own.

## How a video is decided

| Answer | Rule | Otherwise |
| --- | --- | --- |
| Kind | Qwen3-Embedding-0.6B: mean of "title + first 1,500 characters" and "title + channel", the closest one | none only when nothing can be read |
| Topic | the same, over the 18 review topics | none only when nothing can be read |
| Level | C1 when ≥ 150 words a minute **and** ≥ 15% of words outside the 2,000 most common (en, es, it, pt, ru) | none; no other level is assigned |
| Availability | only when `availabilityKnown` is false: what the Apify actor `thenetaji/youtube-video-details-scraper` says | nothing is reported; retried, then DLQ |
| Spoken language | only for `GENERATED` tracks: `py3langid` on the caption text, probability ≥ 0.99. Neither Supadata nor the Apify actor reports the audio language. Supadata does not say whether a track is automatic, so it is read from the timing: 70% or more of lines overlapping the next is `GENERATED`, 5% or less is `MANUAL`, anything between is sent as `MANUAL` with `kindKnown: false` | omitted; a `MANUAL` track can be a translation |

The margins (kind 0.11, topic 0.10) no longer decide whether a group is set, only how it is
reported: `SORTED` when the video has a title, 200 characters of speech and both leads reach their
margin; `GUESSED` otherwise, with the two leading answers, for an admin to confirm. Under 200
characters the title and channel alone are read (`titleOnly`). No title and under 200 characters:
`NOT_SORTABLE`, no kind and no topic. An attempt that ends in an error is reported `FAILED` with the
error's class, each time it is retried. By the measurement below a guess at margin 0 is right for
about 3 kinds in 4 and 1 topic in 2.

## Measured (2026-12-26)

37 real videos (public caption tracks: Portuguese 16, Italian 7, Spanish 8, Russian 5, English 1),
labelled by hand from title and opening by one person (an AI), who also gave the levels. Margins
were picked on this same set, so read the precision as optimistic.

| Answer | Assigned / videos | Correct |
| --- | --- | --- |
| Kind | 8 / 37 | 8 |
| Topic | 4 / 37 | 4 |
| Level | 5 / 37 | 5 |
| Spoken language, YouTube automatic tracks | 8 / 8 | 8 |
| Spoken language, if all 37 arrived marked `GENERATED` | 36 / 37 | 34 |

| Lead at least | Kind correct / assigned | Topic correct / assigned |
| --- | --- | --- |
| 0 | 27 / 37 | 18 / 37 |
| 0.04 | 23 / 27 | 10 / 13 |
| 0.08 | 11 / 12 | 7 / 8 |
| 0.10 | 9 / 10 | 4 / 4 |
| 0.12 | 7 / 7 | 4 / 4 |

Limits of this:

- News, story and song have one example or none: their precision is unknown.
- Vocabulary rarity did not separate the hand levels at all, and speech rate only at the fast end.
  Lower levels need a labelled set and probably another signal.
- A translated subtitle track is detected as the language of the translation (2 of 37: an English
  talk with Russian subtitles, a Portuguese lesson with English ones). The hosted caption service
  does not say whether a track was uploaded, so all its tracks are marked `MANUAL` and give no
  spoken language, automatic ones included.

## Availability (run against the real actor, 2026-12-27)

| Actor field | Reported as |
| --- | --- |
| `isPrivate`, `isUnlisted` | `privacy` |
| `playableInEmbed` (left out for an age-gated video) | `embeddable` |
| `isFamilySafe` false | `ageRestricted` true |
| no item for the video | `privacy` `PRIVATE`, but only when a second run returns the reference video and not this one |
| `madeForKids` (present only when true) | not reported: the backend does not look at it |

Seen right on one public, two unlisted, one non-embeddable, one age-gated, one made-for-kids and one
invalid id. No truly private video was at hand: it is expected to be skipped like the invalid one.

| Measured | Value |
| --- | --- |
| Cost, one video (free plan) | 0.001 USD (0.00005 start + 0.00095 result), so 0.10 USD per 100 |
| Cost, private or removed video | about 0.0011 USD: the failed or empty run, then two ids of which one is billed |
| Worker on the local stack, one video | one run, 3.0 s in the actor, 0.001 USD |
| Latency, one synchronous call | about 3.5 s (failed run); runs of 9 and 6 ids took 13 s and 7 s |

- Batching saves only the start fee (5%), so the worker asks one video at a time.
- Rejected: `api-center/youtube-scraper` (one video a run, 2 of 2 runs failed in its own proxy, no
  made-for-kids), `deepmine/youtube-scraper` (embedding always empty, most fields empty).
- `video.public.availability-requested` v1 is the repeated check: the worker only looks up
  availability and answers `PUT /api/videos/public/{videoId}/availability`, so groups are never
  touched. The backend asks listed videos every 30 days and unlisted ones every 90, which also
  undoes a wrong "private".
