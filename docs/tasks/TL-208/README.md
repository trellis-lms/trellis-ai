# TL-208 — [AI] Transcript source registry: youtube-transcript-api, Apify Dami / Streamers / deAPI, daily spend cap

Jira: [TL-208](https://tama-nguyen.atlassian.net/browse/TL-208). Status: To Do, observed 2026-12-21.
Repository: trellis-ai, branch `feat/TL-208-caption-source-registry`. Phase A is implemented there. Its live Dami dry run (phase A's "Done when") is still open and needs the owner's Apify token.

| Document | Purpose / status | Affected areas | Commits |
| --- | --- | --- | --- |
| [caption-sources-plan.md](caption-sources-plan.md) | Draft for owner review, 2026-12-21: source registry; order, caps and API keys an admin changes at runtime (keys entered on the page, stored encrypted: owner decision 2026-12-21) | trellis-ai `apps/video-transcript`; backend `trellis-learning-content` (policy, usage, permission, OpenAPI); web admin page | branch `feat/TL-208-caption-source-registry` |

Related: TL-205 (research and shadowing plan, in trellis-web), TL-207 (backend transcripts), TL-202 (permission table).

Mock UI (2026-12-21, trellis-web, commit `99cea52` on `feat/TL-215-personalized-video`): the admin page of section 5 is built on sample data at
`/admin-preview/caption-sources` (`entities/adminCaptionSources`, `features/admin/captionSources`). No source is
called and nothing is stored outside the browser.
Since commit `03b2bce` it also has the connected accounts and their usage charts (section 5).
