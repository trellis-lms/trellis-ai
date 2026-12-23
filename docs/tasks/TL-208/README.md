# TL-208 — [AI] Transcript source registry: youtube-transcript-api, Apify Dami / Streamers / deAPI, daily spend cap

Jira: [TL-208](https://tama-nguyen.atlassian.net/browse/TL-208). Status: In Progress, 2026-12-23.
Repository: trellis-ai. Phase A is merged (PR 13). Phase C is on branch `feat/TL-208-worker-policy`.
Phase E (Streamers and deAPI adapters) keeps the task open. The live Dami dry run of phase A still
needs the owner's Apify token.

Phase C follows §12.5 of `docs/tasks/TL-207/caption-sources-backend-plan.md` in trellis-backend: the
worker reads the policy and keys, reserves and settles each call, and reports cool-downs and refused
keys. The environment's keys and the file order apply only with `control = "local"`. Fetching and
reporting are separate: a result is stored locally until the backend accepts it
([runtime reference](../../guide/reference.md#running-a-worker-in-a-container)).

| Document | Purpose / status | Affected areas | Commits |
| --- | --- | --- | --- |
| [caption-sources-plan.md](caption-sources-plan.md) | Draft for owner review, 2026-12-21: source registry; order, caps and API keys an admin changes at runtime (keys entered on the page, stored encrypted: owner decision 2026-12-21) | trellis-ai `apps/video-transcript`; backend `trellis-learning-content` (policy, usage, permission, OpenAPI); web admin page | phase A: PR 13; phase C: branch `feat/TL-208-worker-policy` |

Related: TL-205 (research and shadowing plan, in trellis-web), TL-207 (backend transcripts), TL-202 (permission table).

Mock UI (2026-12-21, trellis-web, commit `99cea52` on `feat/TL-215-personalized-video`): the admin page of section 5 is built on sample data at
`/admin-preview/caption-sources` (`entities/adminCaptionSources`, `features/admin/captionSources`). No source is
called and nothing is stored outside the browser.
Since commit `03b2bce` it also has the connected accounts and their usage charts (section 5).
