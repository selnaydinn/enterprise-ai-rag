# Development

## Running the backend without Docker

```bash
python -m venv venv
venv\Scripts\activate            # Linux/macOS: source venv/bin/activate
# On Linux, install the CPU-only torch first to avoid the large GPU build:
# pip install torch==2.12.1 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-dev.txt
uvicorn main:app --reload
```

`requirements.txt` contains the app dependencies (pinned); `requirements-dev.txt` adds the test and lint tools.
The Docker image uses Python 3.13 like the local venv and CI.

## Code layout

| Part | Where | Notes |
|---|---|---|
| API | `main.py`, `schemas.py` | Endpoints, request/response models, startup checks (`lifespan`) |
| Authentication | `core/auth.py` | Password check, signed session token and cookie, `require_auth` dependency, login lockout (`LoginGuard`) |
| Settings | `core/settings.py` | All settings in one `pydantic-settings` class |
| Logging | `core/log_setup.py` | Text/JSON log format, request ID (`RequestIdMiddleware`, `X-Request-ID`), per-request summary line |
| Metrics | `core/metrics.py` | Prometheus metric definitions and the `/metrics` server; see [Metrics](#metrics) |
| Monitoring | `monitoring/` | Prometheus config, Grafana data source and dashboard; see [Monitoring](#monitoring-prometheus--grafana) |
| Model / DB / LLM | `core/config.py` | Created lazily once (`get_embeddings`, `get_db`, `get_llm`, `get_reranker`), loaded at startup |
| Ingestion | `services/ingestion.py` | PDF → chunks (`split_pages`, `prepare_chunks`) → ChromaDB (`process_pdf`), document deletion |
| Database build | `scripts/build_db.py` | Builds a new database from the PDFs; see [configuration.md](configuration.md#building-a-database) |
| Query | `services/query.py` | Retrieval, threshold, reranking (`rerank_chunks`, shared `rerank_scores` with eval), prompt, real token counting (`usage_metadata`), startup warm-up (`warm_up`), per-question timing log (`Süreler: ...`) |
| Circuit breaker | `services/circuit_breaker.py` | Stops calling Gemini for a while after repeated errors; see [Circuit breaker](#circuit-breaker) |
| Fake LLM | `services/fake_llm.py` | Gemini replacement for load tests (`LLM_MODE=fake`); see [configuration.md](configuration.md#fake-llm-mode) |
| Load test | `scripts/load_test.py` | See [Load test](#load-test) |
| Token limit | `services/usage.py` | Global token counter stored in SQLite |
| Frontend | `rag-frontend/` | `app/page.tsx` (login gate), `components/Workspace.tsx` (the app), `components/LoginForm.tsx`, `services/api.ts` (all requests, `credentials: "include"`, `401` → login screen), `types/` |
| Evaluation | `eval/` | See [`eval/README.md`](../eval/README.md) |

If an upload fails after chunks were written (an error halfway through embedding, or after it), `main.py`
`rollback_chunks` deletes that PDF's chunks by `pdf_hash` (`services/ingestion.py` `delete_chunks_by_hash`) before
removing the file, so no chunks without a file are left and the same PDF can be uploaded again. Chunk ids come from the
PDF hash and Chroma writes with upsert, so processing the same PDF again never duplicates chunks.

Uploads and deletions share one lock (`UPLOAD_LOCK` in `main.py`), so a deletion cannot run while the same document
is half-ingested. Embedding and Gemini calls run in a thread pool, so other requests are not blocked.

## Tests and code quality

```bash
python -m unittest discover tests      # backend unit tests
ruff check .                           # Python lint (rules in ruff.toml: E4, E7, E9, F)

cd rag-frontend
npx tsc --noEmit                       # type check
npm run lint                           # ESLint
```

- **No real services in tests.** `tests/_guards.py` (installed by `tests/__init__.py`) blocks creating the real
  Gemini client, ChromaDB connection, embedding model or reranker model, and any network access outside localhost. The
  guard raises a `BaseException`, so it cannot be swallowed by an `except Exception` block and turned into a passing
  `500` test. Mock `get_db` / `get_llm` / `get_qa_chain` / `get_reranker` instead (see `tests/test_upload.py`,
  `tests/test_query.py`).
- **Authentication in tests.** Endpoint tests call `bypass_auth(self, main)` (`tests/test_upload.py`) in `setUp`,
  which overrides `require_auth` for that test. Authentication itself is tested in `tests/test_auth.py`; it also checks
  that every endpoint except the public ones returns `401` without a session, so a new endpoint without
  `Depends(require_auth)` fails the tests.
- **PDF-based tests** read the real `uploaded_pdfs/meb_yonetmelik.pdf` and are skipped when it is missing (e.g. in CI).
- **Frontend:** there are no unit tests yet; the frontend is checked with TypeScript and ESLint.

## Load test

`scripts/load_test.py` sends the golden (80) and negative (55) questions to the running app with several simultaneous
users and summarizes latency and status codes. It only runs in fake LLM mode ([configuration.md](configuration.md#fake-llm-mode)):
if `GET /health/ready` does not report `"llm_mode": "fake"`, it stops, so the Gemini quota is never used.

```bash
# .env: LLM_MODE=fake, then start the production setup (no --reload)
docker compose -f docker-compose.yml up -d --build

python scripts/load_test.py --concurrency 1 2 --limit 20                 # first try, ~5 min
python scripts/load_test.py --concurrency 1 2 4 8                        # full run, ~1 hour
python scripts/load_test.py --pause 120 --limit 5                        # effect of idle time
```

- **Closed loop:** `--concurrency N` means N users at the same time; each sends a question, waits for the answer, then
  sends the next. Several values run one after another with the same questions.
- **Questions:** `--limit` picks golden and negative questions in proportion (20 → 12 + 8), always the same ones, so
  runs can be compared. Use all questions for the real measurement; with 8 users use at least ~50.
- **Login:** the password is read from `APP_PASSWORD` in `.env`. The script tries once and stops on failure (5 wrong
  attempts lock the login for 15 minutes).
- **Output:** per level, HTTP codes, answer types (`success` / `no_result`), p50 / p95 / max latency (separately for
  answers, no-result and errors) and requests per second. The summary and every request are also written to
  `scripts/stress-results/load-<date>-<time>.json` (git-ignored); `--out` chooses another path.
- Each request has `X-Request-ID: load-<time>-c<N>-<n>`, so its `Süreler:` log line can be found. Watch memory in a
  second terminal with `docker stats meb_rag_backend`. For fake errors set `FAKE_LLM_ERROR_RATE` in `.env` and restart.
- **CPU and throttling:** with `--container meb_rag_backend` the script reads the container's CPU counters
  (`/sys/fs/cgroup/cpu.stat`, via `docker exec`) before and after each level and reports the average cores used and
  how often Docker paused the container because the `cpus` quota ran out (throttling). The container's
  `OMP_NUM_THREADS` is written to the result file too. If the counters cannot be read, the test continues without them.

## CI

`.github/workflows/ci.yml` runs on every pull request to `main`:

- `backend-test`: Python 3.13, CPU-only torch, `requirements-dev.txt`, `ruff check .`, unit tests.
  There is no `.env` in CI, so the defaults from `core/settings.py` are used.
- `frontend-static-test`: Node 22, `npm ci`, `tsc --noEmit`, ESLint.

## Dependency updates

- **Dependabot** (`.github/dependabot.yml`) opens pull requests for new versions: npm and pip weekly, GitHub Actions
  and the Docker base image monthly. Frontend minor/patch updates are grouped into one PR, and so are the
  `langchain*` packages with `google-genai` and `httpx2` (they depend on each other's versions; one at a time they
  broke CI). Major updates of `@types/node` and `typescript` and new Python versions of the Docker image are ignored;
  they are done by hand. Nothing is merged automatically; each PR runs CI, and CI runs again on `main` after every
  merge (merged together, PRs that were green on their own can still break). Vulnerability alerts and security PRs are enabled separately in the GitHub repository
  settings (Settings → Code security).
- **Prometheus and Grafana images** (`docker-compose.yml`) are checked monthly by Dependabot's `docker-compose` entry.
  Prometheus stays on the LTS line: only patch updates are proposed; move to a new LTS by hand. CI does not run the
  monitoring containers, so before merging such a PR start them locally (`docker compose --profile monitoring up -d`)
  and check that Grafana opens the dashboard.
- **torch is ignored** by Dependabot: its version is pinned in three places (`requirements.txt`, `Dockerfile`,
  `.github/workflows/ci.yml`) and must be updated in all of them together, by hand.
- **Re-run the eval** before merging updates of `chromadb`, `sentence-transformers`, `langchain*` or `pypdf`. Passing
  unit tests do not show retrieval quality changes (different embeddings, search or extracted PDF text).
- **pip-audit** (in `requirements-dev.txt`) checks the backend requirements against known vulnerabilities. It is not
  part of CI; run it by hand, e.g. before a release:

  ```bash
  pip-audit -r requirements.txt
  ```

  Some reported issues may not apply to this project (for example, ChromaDB server/auth issues, since the app uses the
  embedded client). Check the description before acting.

## Logging

All modules log to the `EnterpriseAI` logger; the level comes from `LOG_LEVEL`. With `LOG_LEVEL=DEBUG` you also see
chunks rejected by the score threshold and embedding progress. Questions are logged in full (a deliberate choice);
passwords and API keys never are.

**Request ID.** Every request gets an ID (`core/log_setup.py`). A valid incoming `X-Request-ID` header (up to 64
characters, letters, digits and `-`) is kept; otherwise a new one is generated. The ID is returned in the
`X-Request-ID` response header (also on unhandled `500` errors) and appears in every log line of that request,
including code running in the thread pool (`/query/`, PDF processing) and uvicorn's access line. Log lines outside a
request (startup, model loading) show `-`. When a request finishes, one summary line is logged
(`GET /documents/ 200 (45 ms)`; `WARNING` for `5xx`). To follow one request, search the log for its ID.
Successful health checks (`/health/*`, called by Docker every 30 s) are not logged, neither the summary nor uvicorn's
access line; failed ones are.

**Format.** `LOG_FORMAT=text` (default):

```
2026-11-12 18:03:14 WARNING [a3f9c2...] EnterpriseAI: Gemini çağrısı başarısız (timeout, ReadTimeout).
```

`LOG_FORMAT=json` writes one JSON object per line (`ts` in UTC, `level`, `logger`, `request_id`, `msg`, and `exc`
with the traceback when there is an error), for tools such as Sentry or Loki. uvicorn's own logs use the same format.

## Metrics

The app exposes Prometheus metrics (`core/metrics.py`) on a separate port, `METRICS_PORT`. Logs describe single
events; metrics are running totals that Prometheus reads (scrapes) at intervals and stores over time. The values live
in the app's memory and start from zero when it restarts.

- **Where:** in Docker `METRICS_PORT=9100`. In the development setup open `http://localhost:9100/metrics`; in
  production the port is not published (see [configuration.md](configuration.md#docker)). Without `METRICS_PORT`
  (local runs, tests) no server is started.
- **One worker:** the server runs as a thread in the app process, so it only works with a single uvicorn worker (as
  now). With several workers each would try to open the port; the library's multiprocess mode would be needed.

| Metric | Type | Labels | |
|---|---|---|---|
| `http_requests_total` | counter | `method`, `route`, `status` | Requests. Successful health checks are not counted (failed ones are) |
| `http_request_duration_seconds` | histogram | `method`, `route` | Request duration; buckets from 0.05 s to 900 s (uploads take minutes) |
| `rag_stage_duration_seconds` | histogram | `stage` (`search`, `rerank`, `llm`) | Same numbers as the `Süreler:` log line; stages that did not run are not observed. `llm` is the fake LLM in fake mode |
| `rag_no_result_total` | counter | `reason` | Unanswered questions: `e5_threshold`, `rerank_threshold`, `bilgi_yok` (Gemini found no answer), `empty_answer` (Gemini returned nothing), `empty_db`, `unexpected_empty` (search returned nothing although the database has chunks; a fault, worth an alert) |
| `llm_errors_total` | counter | `kind` (`timeout`, `quota`, `server`, `connection`) | Failed LLM calls, also counted in fake mode |
| `llm_tokens_total` | counter | `kind` (`input`, `thinking`, `output`) | Gemini tokens; not counted in fake mode (made-up numbers) or when Gemini sends no usage data |
| `rag_llm_mode` | gauge | `mode` (`gemini`, `fake`) | `1` for the active mode; shows a server left in fake mode |
| `llm_circuit_state` | gauge | — | Circuit breaker state: `0` closed, `1` open, `2` half-open |
| `llm_circuit_opens_total` | counter | `kind` | How often the circuit opened, by the error that opened it |
| `llm_circuit_rejected_total` | counter | — | Questions rejected with `503` while the circuit was open (not in `llm_errors_total`: Gemini was not called) |
| `process_*`, `python_*` | — | — | Memory, CPU, open files, GC; added by the library (`process_*` only on Linux, i.e. in Docker) |

**Labels.** `route` is the route template (`/documents/{name}`), never the real path; requests that match no route
(`404`, CORS preflight `OPTIONS`) are `unmatched`. Question text, file names, users, IPs and request IDs are never
labels: they would leak data and create a new series for every value.

Reading a histogram: `_bucket{le="0.5"} 5` means 5 requests took 0.5 s or less; `_sum / _count` is the average.
Percentiles (p95), rates and alerts are PromQL queries in Prometheus; see below.

## Monitoring (Prometheus + Grafana)

The app only exposes the current totals. Prometheus reads (scrapes) `rag-backend:9100/metrics` every 15 s and stores
the values over time; Grafana queries Prometheus and draws the dashboard. How to start them:
[configuration.md](configuration.md#monitoring).

| File | Role |
|---|---|
| `monitoring/prometheus.yml` | What Prometheus reads and how often (retention is a start option in `docker-compose.yml`) |
| `monitoring/grafana/provisioning/datasources/prometheus.yml` | Adds the Prometheus data source at startup (fixed `uid: prometheus`, used by the dashboard) |
| `monitoring/grafana/provisioning/dashboards/dashboards.yml` | Loads the dashboards in `monitoring/grafana/dashboards/` |
| `monitoring/grafana/dashboards/rag-backend.json` | The "RAG Backend" dashboard |

**Dashboard.** Rows: status (backend reachable, circuit breaker, LLM mode, 5xx in the selected range), traffic by
route and status, `/query/` p50/p95 and p95 per stage, no-result reasons, LLM errors and rejected questions, tokens,
memory and CPU against the container limits. Counts use `increase` (requests per interval) rather than `rate`, as
traffic is low; percentiles with only a few requests are rough, and ranges without requests are empty.

**Changing the dashboard.** It is provisioned from the file with `allowUiUpdates: false`: changes in Grafana can be
tried but not saved. To keep a change, export it (Share → Export → JSON), replace `rag-backend.json` with it, check the
data source `uid` is still `prometheus`, and restart Grafana. Configuration lives in the repository, not in Grafana's
volume, so the same dashboard appears on any machine.

**Useful PromQL** (Prometheus query page, or a new Grafana panel):

```promql
up{job="rag-backend"}                                              # 1 = backend reachable
sum by (status) (increase(http_requests_total[1h]))                # requests per status in the last hour
histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{route="/query/"}[1h])))
sum by (reason) (increase(rag_no_result_total[1d]))                # unanswered questions per reason, last day
```

Counters only grow and restart from zero with the app; always read them with `rate` / `increase`, which handle the
restart. To fill the dashboard without spending the Gemini quota, run the load test in fake mode ([Load test](#load-test)).

Alerts (Grafana alerting and a notification channel) are not set up yet (`notes2.md` Faz 6b).

## Circuit breaker

When Gemini is down, every question would wait for both attempts (about 40 s) and still fail.
`services/circuit_breaker.py` stops calling Gemini for a while after repeated errors, so users get a quick `503`
instead.

| State | Behavior | Next |
|---|---|---|
| closed | Normal; every question goes to Gemini. Consecutive errors are counted | `circuit_failure_threshold` (3) consecutive errors → open |
| open | Questions are rejected with `503` before search and rerank (no CPU used), Gemini is not called | After `circuit_open_seconds` (40) → half-open |
| half-open | One question goes through as a trial; others arriving meanwhile get `503` at once | Trial answered → closed; trial failed → open again (timer restarts) |

- **Counted errors:** only temporary ones, `timeout`, `connection`, `server` and `quota`. Unclassified errors (wrong
  key or model name, `500`) do not count, as waiting does not fix them. `BILGI_YOK` and empty answers are not errors:
  Gemini answered, so they count as success. A success resets the count.
- **Trial without Gemini:** if the trial question ends before reaching Gemini (filtered by a threshold, empty
  database, or an unexpected error), the trial is released and the next question becomes the trial; otherwise the
  circuit would stay half-open forever.
- **Response:** `503` with the quota message if the circuit opened because of the quota, otherwise the server message;
  also `503` (not `504`) when it opened because of timeouts, since this request did not wait. The `Retry-After`
  header gives the seconds left (`10` while a trial is running). No tokens are recorded.
- **Readiness:** `/health/ready` shows `llm_circuit` but still returns `200`, because restarting the container would
  not fix Gemini.
- **Logs and metrics:** `WARNING` when the circuit opens, `INFO` for the trial, closing and each rejected question;
  metrics `llm_circuit_*` ([Metrics](#metrics)).
- **Fake mode:** fake errors count too, so it can be tried without Gemini: `LLM_MODE=fake` and
  `FAKE_LLM_ERROR_RATE=1` in `.env` (`FAKE_LLM_ERROR_KIND=connection` fails at once), three questions, then the fourth
  is rejected immediately.
- The state is in the process memory: it starts closed on restart and, like the metrics, assumes a single worker.
- **Tests:** the breaker is global, so tests that cause LLM errors reset it in `setUp`
  (`get_circuit_breaker.cache_clear()`).
