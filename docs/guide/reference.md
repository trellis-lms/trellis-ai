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
| `TRELLIS_CONTRACTS_DIR` | Where the event schemas are; the image sets `/app/contracts`. |
| `TRELLIS_HEALTH_HOST` / `TRELLIS_HEALTH_PORT` | `/health/live`, `/health/ready`, `/metrics` (default `127.0.0.1:9464`). |

Optional keys of the `video-transcript` and `video-translation` workers (an empty or whitespace-only
value counts as unset; all are masked in logs):

| Variable | Meaning |
| --- | --- |
| `TRELLIS_GEMINI_API_KEY` / `TRELLIS_ANTHROPIC_API_KEY` / `TRELLIS_OPENAI_API_KEY` | LLM keys of the translation worker (Pydantic AI). It uses the first provider in `[worker] providers` (default `gemini`, `anthropic`, `openai`) whose key is set, with `gemini_model`, `anthropic_model`, `openai_model` choosing the model. A quota or rate-limit answer (HTTP 402/429) falls over to the next provider with a key. No key at all: every request reports `NOT_CONFIGURED`. |
| `TRELLIS_SUPADATA_API_KEY` | Supadata hosted captions, used only for requesters that cannot listen (phones, tablets). Unset or empty: that source is skipped. |
| `TRELLIS_APIFY_TOKEN` | Apify token of the Dami Studio caption source. It costs money on every call and there is no daily cap yet, so do not list `dami` in `sources` in a deployment. Unset or empty: that source is skipped. |

The video-transcript worker tries its caption sources in the order of `[worker] sources` (default
`["supadata", "youtube"]`; also `"dami"`). A source without its key is skipped and logged at startup;
the worker refuses to start when none of the listed sources can be built.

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
