# Switchable caption sources: plan

Jira: [TL-208](https://tama-nguyen.atlassian.net/browse/TL-208)

Status: draft for owner review, 2026-12-21. Phase A is merged in trellis-ai; phase C is on branch `feat/TL-208-worker-policy`; B and D are in review; E is not started. Builds on
`trellis-web/docs/tasks/TL-205/shadowing-plan.md` §2 and §5.

## 1. Goal

An admin turns caption sources (YouTube, Dami, Supadata, ...) on and off, reorders them and sets
their daily caps from the admin area. The change applies within a minute, with no code change,
restart or deployment.

Out of scope: question generation from a transcript (after go-live, TL-215 D10), video upload and
ASR, translation providers.

API keys are entered in the admin area and stored encrypted by the backend (owner decision,
2026-12-21; it replaces the first draft, which kept them in the environment). A saved key is never
shown again.

## 2. What exists (2026-12-21)

| Area | State |
| --- | --- |
| `apps/video-transcript` | Two sources wired by hand in `routing.py`: Supadata first for phones and tablets (`preferHostedCaptions`), YouTube for everyone else and as the fallback. Any other source needs code. |
| Dami, Streamers, deAPI | Not in the code. |
| Spend cap | None. Supadata only pauses itself in memory after a 402 or 429. |
| Backend | Owns transcripts (`trellis-learning-content`); the worker reports through `PUT /api/video-transcripts/{id}/result`. It does not know which source answered. |
| Pattern to copy | Maintenance mode (TL-195): a setting in the database, a version check, audit, a cached read. |

## 3. Design

```text
admin page -> backend: caption source policy (order, on/off, caps)
                 ^ read, cached 60 s          ^ reserve before a paid call, then settle
                 |                            |
              trellis-ai worker: registry -> youtube | dami | supadata | streamers | deapi
```

### 3.1 The backend owns the policy

One policy, saved as a whole so that a reorder is atomic. An ordered list of entries:

| Field | Meaning |
| --- | --- |
| `source` | `YOUTUBE`, `DAMI`, `SUPADATA`, `STREAMERS`, `DEAPI` |
| `enabled` | Off means the worker never calls it. |
| `dailyCostCapMicros` | USD in millionths, per UTC day; null for a source with no price per call. |
| `dailyCallCap` | Calls per UTC day; null for no limit. Supadata sells requests, not dollars. |

The list order is the order of use. The policy has a `version`; a stale save is refused. Each save
is audited with who, before and after.

The shared library is not in the list: the backend always checks its stored transcripts before it
asks the worker, so no setting can make Trellis pay twice for one video.

**First policy = today's behaviour as far as possible:** YouTube and Supadata on, the others off. An
admin turns Dami on once its key is saved on the page and a dry run has passed.

### 3.2 The worker has a registry

- A `CaptionSource` protocol and one registry entry per source, like the RAG seams. A new source is
  one adapter, one entry, and one value in the backend's enum.
- The worker reads the policy and keeps it for 60 s. If a reload fails it keeps the last policy. If
  it never loaded one, it uses YouTube only, so an outage never causes unplanned spending.
- One request reads the policy once, so a save halfway does not change a running request.
- A source with no key is skipped, even when enabled.

What each answer does:

| Answer | Next step |
| --- | --- |
| Captions, complete, in the right language | Done |
| Blocked, rate limited, timeout, provider error, cap reached | Next source; a blocked or limited source rests for a cool-down |
| Incomplete transcript | Rejected; next source |
| No captions, or not in this language | Next source; reported only when none has them |
| Video private or removed | Stop |

deAPI transcribes the audio with AI, so it is called only after another source answered "no
captions", whatever its position.

### 3.3 Caps are enforced in one place

Memory in the worker is not enough: a restart or a second worker would forget the spending.

1. Before a paid call the worker **reserves** the expected cost. The backend adds it with one
   conditional update (`spent + cost <= cap`), so parallel workers cannot pass the cap.
2. After the call the worker **settles** with the real cost and the outcome.
3. The reservation key is event id + source + delivery attempt, so a repeated request counts once.
4. If the backend cannot answer, paid sources are skipped and free ones still run.

An unsettled reservation stays counted for the day: the error is on the side of spending less.
deAPI is priced by the minute and the length is unknown before the call, so it reserves a configured
maximum and settles to the real cost.

The same rows give the admin page and TL-205 §5 their figures: calls, successes, errors and cost per
source per day. The usage charts add them up per provider account.

### 3.4 Keys are entered on the page and stored encrypted

One key per **provider account**, not per source: `APIFY` serves Dami, Streamers and deAPI,
`SUPADATA` serves Supadata.

**Saving and showing**

- The key is write-only. The page can set, replace or remove it. The API answers only: set or not,
  last four characters, who saved it and when.
- Saving a key is its own request, apart from the policy, so a reorder never carries a key.
- Changing keys needs its own permission, `caption-source-key:manage`: whoever may reorder sources
  cannot swap the paying account.
- Each change is audited with who, which provider, and set or removed; never the value.

**Storing**

- AES-256-GCM, the method `IdentityMailCipher` already uses. That class belongs to the identity
  module and knows one encryption key, so the shared part goes to `trellis-platform`.
- The encryption key is `TRELLIS_PROVIDER_KEY_ENCRYPTION_KEY`, in the environment and never in the
  database. A second, previous key is accepted for reading, so it can be rotated without asking an
  admin to enter every key again.
- The provider and the encryption key version are authenticated with the ciphertext, so a row
  copied onto another provider does not open.
- A database copy alone therefore reveals no key. Someone with both the database and the backend's
  environment can read them.

**Using**

- The worker reads the keys from its own endpoint, with permission `caption-source-key:read`. Only
  the `transcript-worker` role has it; an administrator does not.
- The answer is `Cache-Control: no-store` and excluded from request logs. The worker keeps keys in
  memory only, as `SecretStr` registered for log masking, and re-reads them with the policy (60 s).
- Outside local development this call goes over HTTPS or a private network.
- A changed key replaces the adapter and ends its cool-down, so a corrected key works within a
  minute. If a reload fails, the worker keeps the keys it has.
- When the provider refuses a key (401 or 403), the worker reports it and the page says
  "Kết nối bị từ chối".

`TRELLIS_APIFY_TOKEN` and `TRELLIS_SUPADATA_API_KEY` (phase A) stay for local dry runs. Once the
worker reads its policy from the backend (phase C) it ignores them, so removing a key on the page
really stops its use.

## 4. API (backend, `trellis-learning-content`)

| Method and path | Caller | Permission |
| --- | --- | --- |
| `GET /api/video-caption-sources` | admin | `caption-source:manage` (new) |
| `PUT /api/video-caption-sources` with `If-Match` | admin | `caption-source:manage` |
| `GET /api/video-caption-sources/usage?days=7` or `30` | admin | `caption-source:manage` |
| `PUT /api/video-caption-sources/providers/{provider}/key` | admin | `caption-source-key:manage` (new) |
| `DELETE /api/video-caption-sources/providers/{provider}/key` | admin | `caption-source-key:manage` |
| `GET /api/video-caption-sources/provider-keys` | worker | `caption-source-key:read` (new) |
| `GET /api/video-caption-sources/policy` | worker | `video-transcript:record` |
| `POST /api/video-caption-sources/{source}/reservations` | worker | `video-transcript:record` |
| `PUT /api/video-caption-sources/reservations/{key}/result` | worker | `video-transcript:record` |
| `PUT /api/video-caption-sources/status` | worker | `video-transcript:record` |

Tables: the policy (one row, versioned), provider keys (ciphertext, encryption key version, last four
characters, who, when), reservations, daily usage per source, and the last status
per source. The transcript also stores the `source` that answered. The new permissions go through
the permission table of TL-202.

`preferHostedCaptions` stays in event v1 but the worker stops reading it: the admin's order applies
to every device (§7, question 1).

## 5. Admin page (web)

"Nguồn phụ đề", under system administration:

- One row per source: position, name, switch, caps, today's calls, cost against the cap, success
  rate, and a state ("Đang dùng", "Đang tắt", "Chưa kết nối", "Đang tạm nghỉ đến 14:30", "Hết hạn mức
  hôm nay").
- Reorder with up/down buttons (keyboard and phone), then "Lưu thay đổi" saves the whole list.
- "Tài khoản kết nối": one row per provider with the sources it serves, "Chưa kết nối", "Đã kết nối"
  or "Bị từ chối", the last four characters, who and when. "Kết nối" / "Đổi mã" opens a dialog with one
  masked field, empty every time; "Ngắt kết nối" asks first and names the sources that will stop.
  Without `caption-source-key:manage` the section is read-only.
- "Mức dùng" (owner request, 2026-12-21): one chart per provider account over the last 7 or 30 UTC
  days, today included. Apify plots cost, Supadata plots calls; each also gives calls and success
  rate, and a table with the same figures. Usage belongs to the account, so it continues when the key
  is replaced and stays when it is removed.
- Warnings before saving: every source off, or a source on without a key.
- If someone else saved first, the page says so and reloads their version.
- Five screen states, 375 px, vi/en/zh.

## 6. Phases

| Phase | Repo | Work | Done when |
| --- | --- | --- | --- |
| A | trellis-ai | Registry; YouTube and Supadata moved onto it; Dami adapter; order from the worker's config file | A dry run gets one real video through Dami; changing the order in the file changes the source |
| B | trellis-backend | Policy, encrypted provider keys, reservations, usage, status, permissions, contracts | Two parallel reservations cannot pass the cap; a stale save is refused; no response, log or audit row holds a key, except the worker's own endpoint |
| C | trellis-ai | Worker reads the policy and keys, reserves, settles, reports status | Turning a source off stops calls to it within a minute, and a key saved on the page is used within a minute, with no restart |
| D | trellis-web | Admin page, mock first (done), then the real API | An admin switches Supadata to Dami and the next video uses Dami |
| E | trellis-ai | Streamers and deAPI adapters | A video without captions is transcribed when deAPI is on |

A and the mock of D can start now and in parallel. In A only free sources and a manual Dami dry run
are used; **Dami is not enabled in a deployment before C**, because the cap does not exist yet.

Checks follow each repo's own gate and test policy (T5).

Phase A, as built: `sources/` holds the adapters (`youtube`, `supadata`, `dami`), a registry and a
router. `[worker] sources` sets the order (default `supadata`, `youtube`, i.e. today's behaviour, with
Supadata still only for requesters that cannot listen). Dami needs `TRELLIS_APIFY_TOKEN` and is not
in the default order. Still open: the live Dami dry run that phase A's "Done when" asks for; it needs the owner's Apify token and spends money; no cap exists
until phases B and C.

## 7. Open questions for the owner

1. Same order for every device? Today a desktop never uses Supadata because it can fall back to
   listening mode. Proposed: yes, one order; the caps limit the cost.
2. Jira: phase B fits TL-207 and phases A, C, E fit TL-208. Phase D has no ticket yet.

## 8. Changes to earlier decisions

TL-205 §2 says Supadata is not used. With this plan it stays as a source the admin can switch off
(owner request, 2026-12-21). The rest of §2 (sources, prices, starting cap of $0.16 a day) stands;
its order becomes the recommended order, which the admin may change.

## 9. Risks

- Accepted: a crash between a paid call and its settle can lead to two calls for one charge, because
  the redelivered event reuses the reservation key.
