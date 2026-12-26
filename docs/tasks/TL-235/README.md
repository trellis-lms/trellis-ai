# TL-235: sorting public videos (`apps/video-public-sort`)

The worker consumes `video.public.sort-requested` v1 and answers with one
`PUT /api/videos/public/{videoId}/groups`. Backend design: `docs/tasks/TL-235/README.md` in
trellis-backend. Length band and caption kind are the backend's own.

## How a video is decided

| Answer | Rule | Otherwise |
| --- | --- | --- |
| Kind | Qwen3-Embedding-0.6B: mean of "title + first 1,500 characters" and "title + channel", lead of the first kind over the second ≥ 0.11 | none |
| Topic | the same, over the 18 review topics, lead ≥ 0.10 | none |
| Level | C1 when ≥ 150 words a minute **and** ≥ 15% of words outside the 2,000 most common (en, es, it, pt, ru) | none; no other level is assigned |
| Availability | only when `availabilityKnown` is false: what the Apify actor `api-center/youtube-scraper` says | nothing is reported; retried, then DLQ |
| Spoken language | only for `GENERATED` tracks: `py3langid` on the caption text, probability ≥ 0.99. Neither Supadata nor the Apify actor reports the audio language. Supadata does not say whether a track is automatic, so its tracks arrive as `MANUAL` | omitted; a `MANUAL` track can be a translation |

No title, or under 200 characters of speech: no kind and no topic.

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
- Privacy, embedding and age limit come from the actor's published output. It has not been run: no
  Apify key yet. Supadata's video metadata has none of the three fields.
