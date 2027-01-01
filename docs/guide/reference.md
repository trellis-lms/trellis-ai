# Runtime reference: workers in containers, backend client, RAG providers, CLI commands

Read the matching section before deploying a worker, calling the backend, adding a RAG provider or
adding a CLI command. Repo rules: [AGENTS.md](../../AGENTS.md).

## Running a worker in a container

Without `--config`, `trellis worker run <name>` reads the environment:

| Variable | Meaning |
| --- | --- |
| `TRELLIS_EVENTS_TRANSPORT` | `kafka` or `inmemory` (default). In-memory without `--input` idles until SIGTERM. |
| `TRELLIS_KAFKA_BOOTSTRAP_SERVERS` | Required for `kafka`. |
| `TRELLIS_DATABASE_URL` | Worker database (inbox + worker tables). Unset = in-memory stores. Masked in logs. |
| `TRELLIS_STATE_DIR` | Local state that must survive a restart. Default `~/.local/state/trellis`; the image sets `/app/state`. |
| `TRELLIS_CONTRACTS_DIR` | Where the event schemas are; the image sets `/app/contracts`. |
| `TRELLIS_HEALTH_HOST` / `TRELLIS_HEALTH_PORT` | `/health/live`, `/health/ready`, `/metrics` (default `127.0.0.1:9464`). |

Optional keys of the `video-transcript` and `video-translation` workers (an empty or whitespace-only
value counts as unset; all are masked in logs):

| Variable | Meaning |
| --- | --- |
| `TRELLIS_GEMINI_API_KEY` / `TRELLIS_ANTHROPIC_API_KEY` / `TRELLIS_OPENAI_API_KEY` | `video-translation` with `[worker] control = "local"` only (a dry run). Deployed, the worker asks the backend at every job for the providers, order, models and keys an administrator saved, so no variable is set. The next provider is asked on a rate or quota limit, a refused key, no credit or an unknown model; a refused key is reported back. A rate or quota limit, an empty balance or an overloaded service (503/529) is reported with its reason, and an answer from that provider clears it, so the admin page shows why it is not answering. No usable provider: the request reports `NOT_CONFIGURED`. Tokens used are reported per provider. A retry reuses the batches this process already translated. `[worker] word_meanings` (default on, see `video-translation.example.toml`) also reports the meanings of words worth learning; `false` sends the translated lines only. |
| `TRELLIS_SUPADATA_API_KEY` / `TRELLIS_APIFY_TOKEN` | Keys for a local dry run of the video-transcript worker (`[worker] control = "local"`) only. A deployed worker ignores them and uses the keys saved on the admin page. |

The video-transcript worker takes its caption sources from the backend's admin page "Caption
sources": which are on, their order, their daily caps and the provider keys. It reads them again at
least once a minute, so a change needs no restart. Before each call it reserves the cost and settles
it afterwards. A Dami Studio call reserves `[worker] dami_max_charge_usd` (0.002); a delivered
transcript is booked at `dami_price_usd` (0.0009, at most the ceiling), an unclear call keeps the
ceiling. When the backend does not answer, it keeps what it last read, free sources still run
and paid ones are skipped; if it never read a policy it uses YouTube only. Its user needs the
`transcript-worker` role, and outside a developer's machine `TRELLIS_API_URL` must be HTTPS or a
private network, because the keys travel over it.

A fetched result is stored in `TRELLIS_STATE_DIR` before it is reported, so a backend outage costs
neither the event's attempts nor a second fetch. In a deployment `/app/state` must be a mounted
volume (`-v video-transcript-state:/app/state`), or pending reports are lost when the container is
replaced. No answer, 401, 403, 409, 429 and 5xx are retried with jittered backoff
(`TRELLIS_REPORT_RETRY_BASE_DELAY_S` 1, `..._MAX_DELAY_S` 300, `..._BUDGET_S` 3600); after the budget
the report waits for a restart or a new request for the transcript. A report for a transcript that no
longer exists (404), or that a newer request has superseded (409 `VIDEO_TRANSCRIPT_RESULT_STALE`),
is dropped. `/metrics` has
`trellis_worker_pending_reports` and `trellis_worker_oldest_pending_report_age_seconds`. A rejection
that arrives after the event was acknowledged is logged as an error, not sent to the DLQ.

With `control = "local"` the worker follows `[worker] sources` and the environment's keys instead,
with no cap: a dry run on a developer's machine, never a deployment.

Automatic captions without punctuation are punctuated by a model that runs inside the
video-transcript worker on CPU. Install its runtime with the `punctuation` extra (build with
`WORKER_EXTRAS="kafka postgres punctuation"`); without it, or with `[worker]
restore_punctuation = false`, tracks are joined as they come. The model (about 235 MB) is downloaded
in the background when the worker starts, into `HF_HOME`, which the image sets under `/app/state`;
tracks fetched before it is ready are not punctuated. A track that would take longer than
`[worker] punctuation_budget_s` (10 seconds) to punctuate is delivered as it is, never half done.
The model runtimes of the workers use as many threads as the container's CPU limit.
The worker handles 4 videos at once (`[pipeline] concurrency`). ONNX Runtime sends
telemetry to its vendor unless `ORT_DISABLE_TELEMETRY=1`; the image sets it, and without it the
worker loads no model.

The transcript-readings worker needs no key and no setting of its own. It reads captions and sends
back their readings with the backend user's `video-transcript:record` permission, and computes them
inside the worker: no text goes to an outside service. Its image carries the Japanese dictionary
(build with `WORKER_PACKAGE=trellis-transcript-readings`, `WORKER_NAME=transcript-readings`).

The embedding worker runs two consumers in one process around one copy of an embedding model, which
runs inside the worker on CPU: no text goes to an outside service. Build it with
`WORKER_PACKAGE=trellis-embedding`, `WORKER_NAME=embedding`,
`WORKER_EXTRAS="kafka postgres model"`. The model (about 1.2 GB) is downloaded on first start: set
`HF_HOME` to a folder that survives restarts, such as `/app/state/hf` in the image.

The two consumers, `word-topics` and `video-public-sort`, are their inbox keys and Kafka group ids.
Each has its own source, retries, DLQ, metrics and thread, and handles one event at a time; the model
serves them in the order they ask, so the backlog of one does not hold up the other. Readiness needs
both, and a consumer that fails stops the process, to be restarted whole. Each acts as its own backend
user: `TRELLIS_WORD_TOPICS_DELEGATED_USER_ID` and `TRELLIS_VIDEO_PUBLIC_SORT_DELEGATED_USER_ID` (an
unset one falls back to `TRELLIS_API_DELEGATED_USER_ID`).

The word-topics consumer sorts a saved word and reports with its user's `review-topic:record`
permission.

The video-public-sort consumer sorts a public video. It reports with its user's
`public-video:classify` permission. For a video of unknown availability it asks a metadata scraper
on Apify, paid with the Apify account connected on the backend's admin page (read like the
transcript worker reads it, about 0.001 USD a call); only the video's address leaves the worker.
Each run is reserved against the backend's `AVAILABILITY` daily cap before it starts and settled
after it (`trellis_sdk.spend`). With the cap used up or no account connected no run is started and
the worker asks the backend to put the check off to the next UTC day; with the backend unreachable or
the source switched off the event is retried and then ends in the DLQ.

The health server runs for every long-running worker (not for `--input` runs, and with `--config`
only when `[health] enabled = true`). `trellis worker health <name>` exits 0 only when
`/health/ready` is 200: the poll loop is alive (heartbeat younger than `max.poll.interval.ms`), the
broker and the inbox database answer, and no shutdown is in progress. Liveness never checks
dependencies. Dev/test DDL for the Postgres tables ships as `*.dev.sql` package data; deployed
environments get their schema from the backend's Liquibase changelog.

The local infrastructure stack (Postgres, Kafka, Keycloak) belongs to trellis-backend (decision
T23): start it there, then point these variables at it.

## The backend client

```python
with TrellisClient.from_env() as client:          # TRELLIS_API_URL + TRELLIS_API_TOKEN
    page = client.notification.list_notifications(first=50, audience="ALL")
    view = client.notification.publish_notification(code, idempotency_key=str(uuid4()))
```

Every generated method calls `TrellisHttpClient.request`, so retries, `Retry-After`, token refresh,
correlation/trace headers and `ProblemDetail` -> `ApiError` apply; path parameters are URL-quoted;
responses are validated into the models (unknown fields ignored, so additive API changes do not
break workers). Resources are properties named after the OpenAPI tag (`client.notification`, `client.ops`,
`client.app_config`).

Retries use full-jitter backoff (`HttpClientConfig.retry`), and a `Retry-After` is stretched by up to
`retry_after_jitter` (default 0.5) so workers told to wait the same time do not return together. A
circuit breaker (`HttpClientConfig.breaker`) counts consecutive 429, 503 and connection failures;
after `failure_threshold` (default 5) calls raise `CircuitOpenError` without sending for
`cool_down_s` (default 30), then one probe request decides whether it closes. `CircuitOpenError` is a
`TransientError`, so a worker retries the event later with its own backoff. `enabled = false` turns
the breaker off. The backend sheds load with 503 and `Retry-After` (TL-170); this is the other half.

Workers consume **events**, not REST, for anything the backend publishes; use the client only to
change state the backend owns.

## RAG providers

- Three stages are swappable at deployment time and have a registry: document source, embedder,
  vector store. A product installs a package declaring the entry point (`trellis.rag.sources`,
  `trellis.rag.embedders`, `trellis.rag.stores`), names the provider in config
  (`[rag.embedding] provider = "openai"`), and `build_embedder` calls its `from_config`.
- Chunking and retrieval have **no** registry, on purpose: choosing them is a line of code in the
  product's wiring, not a deployment-time switch.
- `PluginRegistry` imports a provider only when it is asked for, so one whose dependency is missing
  disables itself with a readable reason instead of breaking startup for everything else.
- No provider extras are declared here. An embedding API client, pgvector/Qdrant or an LLM SDK is a
  product decision; advertising empty extras would promise support that does not exist.

## Adding a CLI command

One module per command group in `trellis_cli/commands/` (`config`, `events`, `rag`, `worker`,
`version`), attached in `trellis_cli/main.py`. A command returns an `ExitCode`, writes its result
with `emit(state, data, text)` (so `--format json` works), writes banners with `announce()`
(stderr), and offers `--dry-run` if it has side effects. Raise `TrellisError` subclasses for
expected failures: `main()` maps them to exit codes.

### Google Cloud Translation and its character limit

An administrator may add a Cloud Translation key beside the LLM keys; it has no local form. It is
billed by the character, so the backend keeps a monthly limit per provider and the worker asks for
it before every request:

- A month is Google's billing month, the calendar month in America/Los_Angeles.
- Characters are counted in UTF-16 code units of every string sent, whitespace included.
- The worker books them under a new key (`character-reservations`), then sends. A request that was
  sent, or may have been (an error answer, a timeout, a lost connection), is settled as spent. Only
  one that surely never left (the connection was refused, the name did not resolve) is released.
- Booking a key, settling it or releasing it twice changes nothing; a booking nobody closes stays
  counted. A refused booking sends the batch to the next provider.
