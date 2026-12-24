# Readings for YouTube transcripts: plan

Status: draft for owner review, 2026-12-24. Step A is done, real captions included (section 5.2);
with the improved rules Japanese and Simplified Chinese both pass (5.3). Nothing is built.

## 1. Goal

A learner studying a Japanese or Chinese video sees how each word is read, and a dictation answer
typed in kana is checked against the real reading instead of being let through unchecked.

**Scope (owner, 2026-12-24):** transcripts fetched from a YouTube link only. The input is caption
text; no audio is read. Uploaded videos, speech recognition, forced alignment and pronunciation
scoring are out.

## 2. What exists

| Area | State |
| --- | --- |
| trellis-ai | `video-transcript` and `video-translation` workers. No reading tool and no model runtime installed. |
| Backend | Transcript lines are `startMs, endMs, text`. Server translation already has the flow needed here: ask, one shared request, outbox event, worker result, retry. |
| Web | The "Phiên âm" switch, `ReadingText` and card readings work, on hand-written fixtures. |
| Web format | `pronunciation: string[]`, one reading per Chinese character or per browser-made word. |

**The web format does not fit Japanese.** 今日 is read きょう as a whole, so it has no reading per
character, and 食べる mixes kanji and kana in one word. It also depends on how each browser splits
words. Section 4 replaces it.

## 3. Tools

Sizes are the Linux wheels on PyPI, read 2026-12-24.

| Tool | Use | Licence | Size |
| --- | --- | --- | --- |
| SudachiPy + SudachiDict core | Japanese words and readings | Apache-2.0 (dictionary includes UniDic and part of NEologd) | 2 + 77 MB |
| fugashi + unidic-lite | Japanese second opinion | MIT and BSD; MIT | 1 + 47 MB |
| pypinyin | Chinese pinyin and zhuyin, by phrase | MIT | 1 MB |
| g2pW | Chinese characters with several readings, by context | Apache-2.0 | needs onnxruntime (28 MB), transformers and a model; model size not confirmed |

**Not allowed:** the PyPI packages `pykakasi` and `cmudict` are GPL-3.0. The CMUdict data itself has a
permissive licence, so English (section 8) uses the data file, not that package.

## 4. Design

```text
learner opens a ja/zh transcript
  -> backend: stored readings? yes: return them
              no: one shared request + outbox event
  -> trellis-ai worker: read the lines, compute, PUT the result
  -> backend checks and stores; every later learner gets the stored copy
```

### 4.1 Shape

Each line is a list of pieces. Joined together, the pieces must equal the line's text exactly; the
backend refuses a result where they do not. There are no character offsets, because Python and
JavaScript count some characters differently.

```json
{ "pieces": [
  { "text": "今日", "readings": { "kana": "きょう" } },
  { "text": "は" },
  { "text": "行", "readings": { "kana": "い" }, "uncertain": true },
  { "text": "った" } ] }
```

Chinese pieces carry `pinyin` and `zhuyin`. Both come from the same reading, so the learner can
switch without a new request. Kana on its own has no reading.

### 4.2 Worker (trellis-ai)

- New package `apps/transcript-readings`, worker `transcript-readings`. It is separate from
  `video-transcript` so that the caption worker's image does not carry the dictionaries.
- One `ReadingEngine` Protocol and a registry by language, as for caption sources.
- Two engines read each line. When they agree the reading is sure; when they differ the first
  engine's reading is kept and marked `uncertain`. Nothing is guessed for a word neither knows.
- The neighbouring lines are given as context, because a caption line is often half a sentence.
- Chinese standard: `zh-TW` and `zh-Hant` use Taiwan readings (垃圾 is lèsè); `zh-CN` and `zh-Hans`
  use mainland ones; plain `zh` is decided by the script of the text. `yue` and `zh-HK` get none:
  they may be Cantonese.
- Runs on CPU inside our own service. No text is sent to an outside service.

### 4.3 Backend

- Table `video_transcript_reading`, one row per transcript: status, failure code, engine version,
  `lines` JSONB, timestamps, version. No foreign key. DBML in the same commit. The changeset takes
  the next free number when the branch is rebased (TL-184 uses 014).
- `POST` and `GET /api/video-transcripts/{id}/readings`; `PUT .../readings/result` for the worker.
  Permissions, rate limit and retry rules are those of translation requests.
- Event `video.transcript.readings.requested` v1: `transcriptId`, `language`, `requestedAt`.
- The current engine version is a setting. Older rows are still served and are recomputed on the
  next request.

### 4.4 Web

- `ReadingText` reads pieces; the fixtures and saved cards move to the same shape. A card stores the
  reading of its own word when it is saved.
- Japanese shows furigana. An uncertain reading is shown with a mark and a short explanation, not by
  colour alone.
- Dictation and fill-in accept a kana answer when it matches the reading, and mark it wrong when it
  does not. An uncertain reading, or none, keeps today's "written in kana, not checked".
- No readings yet, or a failure: the switch is hidden and studying goes on as before.

## 5. Step A: measure before building

A script in trellis-ai, no product code. It answers which engines to use.

| Set | Source | Size |
| --- | --- | --- |
| Japanese with known readings | JSUT labels (CC BY-SA 4.0), used to measure and not committed | 500 sentences |
| Chinese with known readings | test split of the CPP data in kakaobrain/g2pM (Apache-2.0), whose training split g2pW was trained on | 500 sentences |
| Hard words, written by us | 今日, 一日, 行った, 人気, 上手, 方; 行, 长, 得, 了, 还, 重; Taiwan and mainland pairs | about 60 |
| Real captions | manual and automatic captions, both languages, checked by hand where engines differ | 100 lines each |

Measured for each engine and for the pair: wrong readings per word, wrong readings **shown as sure**,
share marked uncertain, time for a ten-minute video, memory, installed size.

**Pass:** at most 1% of words wrong and shown as sure, and at most 10% marked uncertain. These are
proposed limits. If g2pW does not clearly beat pypinyin alone on the hard words, it is left out, and
with it the model and its runtime. If a language fails, it does not ship and we report why.

### 5.1 Result, 2026-12-24

Japanese is counted per word that contains kanji, on 250 held-out JSUT sentences. Chinese is counted
on the 500 test sentences, one labelled character with several readings in each.

| Set-up | Wrong, shown as sure | Marked uncertain | Limits |
| --- | --- | --- | --- |
| ja: Sudachi C + fugashi, as section 4.2 designs it | 3.8% | 0.6% | Fails |
| ja: Sudachi C + a list of words known to go wrong | 1.24%, or 0.89% after removing label mistakes | 6.7% | Borderline; 5.0% on our hard words and 2.7% on our caption-like lines |
| zh Simplified, mainland: pypinyin alone | 12.4% | 0% | Fails |
| zh Simplified, mainland: pypinyin + a list | 0.8% | 3.2% of all characters | Passes on this set |
| zh Traditional or Taiwan readings | 10 of 10 Taiwan pairs wrong | 0 | Fails |

- **Two engines do not work as the uncertain mark.** Both Japanese engines come from UniDic and make
  the same mistakes; fugashi adds about 250 MB on disk for almost no gain.
- The Japanese list is learned from JSUT sentences outside the test sample. That text is CC BY-SA, so
  the licence of a derived list must be settled before it ships.
- Digits are a gap in both Japanese engines: 100 or 2020 get no reading and 5分 is read ごぶん.
- Traditional text fails mostly because pypinyin knows few Traditional phrases. Converting it to
  Simplified before the lookup may help; it was not tried, and it does not give Taiwan readings.
- g2pW was not downloaded: its model is 589 MB and its code also imports torch.
- Our own caption lines show kinds of mistakes, not a real error rate; section 5.2 has real captions.
  The Traditional and Taiwan answers were not checked by anyone else.

### 5.2 Real captions, 2026-12-24

Five YouTube videos per language, 20 lines in a row from each, run with the two list set-ups above
unchanged. Claude read every line and judged the readings; no native speaker checked them and nobody
listened to the audio. The caption text is not committed.

| Set | Wrong, shown as sure | Marked uncertain | Limits |
| --- | --- | --- | --- |
| ja, manual captions (303 words) | 4 (1.3%) | 6.6% | Just over on wrong |
| ja, automatic captions (280 words) | 1 (0.4%) | 17.9% | Fails on uncertain |
| ja, both (583 words) | 5 (0.9%) | 12.0% | Fails on uncertain |
| zh Simplified, manual captions (3,422 characters, 1,963 with several readings) | 9 (0.3%; 0.5% of those with several readings) | 2.3% (4.0%) | Passes |

- **Japanese mistakes:** 方 after a person read ほう instead of かた (three times; a fourth is
  arguable and not counted), 服めっちゃ split as 服め, 言う given as ゆう. A rule for 方 after a person
  removes most of them, but must be measured on lines not used here.
- **Japanese uncertain marks** in automatic captions are mostly names, 日本 and counted numbers.
- **Chinese mistakes:** 的当下 (twice, two characters each), 放弃了, 当画家, adverbial 地, 教大家, 第一名.
- **Not counted as mistakes in Chinese:** about 29 words whose second syllable is normally light are
  shown with a full tone (时候, 朋友, 衣服). The tone of 一 is written changed in some words and not in
  others. Both need one display rule before step C.
- **Automatic captions contain wrong words** (高一 for the name 高市, 専任者 for 仙人). Their readings are
  right for the written word, so no engine catches them.
- The samples are small: five mistakes in 583 words fits a real rate of roughly 0.3% to 2%. No Chinese
  video with automatic captions was found, so that case is not measured.

### 5.3 Improved rules on new captions, 2026-12-24

The rules were changed for the mistakes of section 5.2 and frozen before 200 new lines were collected:
ten new videos, 20 lines in a row from each. Judged as in 5.2, with the same limits on trust.

| Set | Wrong, shown as sure | Marked uncertain | Limits |
| --- | --- | --- | --- |
| ja, manual captions (373 words) | 2 (0.5%) | 9.1% | Passes |
| ja, automatic captions (334 words) | 2 (0.6%) | 6.3% | Passes |
| zh Simplified, manual captions (3,373 characters) | 4 (0.1%) | 1.9% | Passes |

- **Labelled sets did not improve.** ja held-out JSUT: 1.31% wrong and shown as sure, against 1.24%
  before; the extra one is 日本 as にほん, which is our choice. zh test sentences: 1.4% against 0.8%;
  the three extra are light tones, which that data writes with their full tone.
- **Japanese mistakes left:** 方 three times (妊娠中の方, 思う方が多い, and 方 がいい split by a space) and
  日本人離れ, which is ばなれ.
- **Chinese mistakes left:** 更有更深刻 (first tone given), 一场电影, 没过几天, 算得上.
- **Rules:** fugashi is dropped. 一 and 不 keep their dictionary tone. Common words get the light tone.
  Numbers are read together with their counter; numbers before mg, kg or a product name get no reading.
- The word lists were written by Claude from general knowledge and no native speaker checked them.
  The Japanese list of risky words comes from JSUT (CC BY-SA 4.0): **settle its licence before step C.**

**Decision (owner, 2026-12-24):** build both Japanese and Simplified Chinese, with the rules of this
section in place of the second engine of section 4.2. Traditional Chinese gets no readings yet.

## 6. Steps

| Step | Work | Repo | Done when |
| --- | --- | --- | --- |
| A | Trial and report (section 5) | trellis-ai | The table is filled and the engines are chosen |
| B | Storage, API, event, contracts | trellis-backend | Build passes; a replayed or wrong result changes nothing |
| C | Worker, SDK update, image | trellis-ai | ruff, mypy, pytest pass; one real transcript goes through locally |
| D | Pieces, furigana, answer checking | trellis-web | Works on a real ja and zh video at 375 px, vi/en/zh, light and dark |

One step at a time. B can start only after A passes. D builds on `fix/answer-checking`.

## 7. Tests that matter

- Pieces joined equal the text, including emoji, full-width digits, mixed Latin and line breaks.
- 今日は (きょう) and 今日 in formal text (こんにち); 行った as いった or おこなった is uncertain unless
  the context settles it.
- Taiwan and mainland readings of the same word differ as expected.
- Two learners open the same new transcript together: one request, one stored result.
- A late, repeated or malformed worker result does not replace a good one.
- Dictation: right kana, wrong kana, kana for an uncertain word, kanji and kana mixed.

## 8. Later, not in this ticket's first delivery

- **Joining caption lines into sentences.** Useful for study, but practice answers and cards point at
  today's lines, so it needs its own design.
- English IPA from the CMUdict data file; Hán Việt from `ph0ngp/hanviet-pinyin-wordlist` (MIT,
  Traditional only, so Simplified text must be converted first).
- Teachers correcting a reading: belongs to lessons (TL-197).

## 9. Owner decisions

| # | Question | Proposal |
| --- | --- | --- |
| 1 | Download the section 3 tools and the two test sets to run step A | Yes, into a separate folder. About 160 MB without g2pW. The g2pW model size is checked and reported before it is downloaded |
| 2 | Uncertain readings | Show them with a mark, rather than hiding them |
| 3 | When readings are computed | On the first opening by any learner, not for every transcript in advance |

## 10. Risks

- Automatic captions contain wrong words. A correct reading of a wrong word is still wrong, and this
  work cannot detect it.
- Two engines can agree on the same mistake. That is why step A counts errors shown as sure.
- Names of people and places are often misread; expect most uncertain marks there.
