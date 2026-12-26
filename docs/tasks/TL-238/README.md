# TL-238: punctuation for automatic captions

Automatic tracks with no punctuation are punctuated before their lines are joined. Only marks and
capitals are written into the caption's own text; line times do not change.

- Applies to `GENERATED` tracks, and to Supadata tracks, which do not say whether they are automatic.
- ONNX Runtime 1.32 has telemetry on by default. The image sets `ORT_DISABLE_TELEMETRY=1`; without it
  no model is loaded.
- "No punctuation" is the joiner's existing test: under one sentence end per 40 words.
- Needs the `punctuation` extra (image: `WORKER_EXTRAS="kafka postgres punctuation"`); the model is
  cached in `HF_HOME`, set by the image to `/app/state/huggingface`. Off: `restore_punctuation = false`. A model that fails to load leaves the
  track as before.

## Model

`1-800-BAD-CODE/punct_cap_seg_47_language` (Apache-2.0), ONNX on CPU, about 235 MB, 47 languages.

## Measured

Mid-sentence cuts, scored against the human track of the same video (YouTube tracks):

| track | language | joined before | small model (shipped) | large model |
|---|---|---|---|---|
| no punctuation | it | 73% | 43% | 33% |
| no punctuation | pt | 89% | 48% | 27% |
| no punctuation | ru | 85% | 48% | 36% |
| **no punctuation** | **all 3** | **82%** | **46%** | **33%** |
| punctuation removed | es (1) | 43% | 32% | 21% |
| punctuation removed | it (1) | 74% | 24% | 16% |
| punctuation removed | pt (2) | 86% | 56% | 39% |

Supadata auto tracks with punctuation removed, scored against their own marks (5 videos):
66% → 53% (large 47%).

| cost on a 10 core Mac | small | large |
|---|---|---|
| CPU per 10 minutes of video | 1.9 s | 3.8 s |
| peak RSS | 0.64 GB | 2.65 GB |

- The target of 20% or less is **not** reached; the small model roughly halves the cuts.
- `1-800-BAD-CODE/xlm-roberta_punctuation_fullstop_truecase` (Apache-2.0) is better but over the
  1.5 GB memory budget, also without the ONNX memory arena, prepacking or graph optimisation.
- `oliverguhr/fullstop-punctuation-multilang-large` (MIT) was not run: 2.2 GB of weights, and it
  does not list es, pt or ru.
- Small sample: one video per language for the first three rows. ja and zh are not measured.
