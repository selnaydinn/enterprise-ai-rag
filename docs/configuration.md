# Configuration

## Backend settings (`.env`)

Copy `.env.example` to `.env` and fill in the values. All settings are defined in one `pydantic-settings` class in
`core/settings.py`; values come from `.env` (or environment variables), otherwise the defaults below are used.

| Variable | Default | Description |
|---|---|---|
| `GEMINI_API_KEY` | — (required) | Gemini API key |
| `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Allowed frontend origins, comma-separated |
| `CHROMA_DIR` | `chroma_db_normalization` | ChromaDB folder, relative to the project root |
| `TOKEN_LIMIT` | `10000` | Global token limit per window. `.env.example` uses `100000` (roughly 30 questions per 6 h at ~3,000 tokens each) |
| `TOKEN_WINDOW_HOURS` | `6` | Window length in hours (must divide 24) |
| `USAGE_DB_PATH` | `data/usage.db` | SQLite file for the token counter (file and folder created automatically). In Docker it is always `data/usage.db` (the `data/` folder is mounted) |
| `LLM_MODEL` | `gemini-2.5-flash` | Gemini model |
| `LLM_TEMPERATURE` | `0.2` | Gemini temperature |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` |
| `LOG_FORMAT` | `text` | `text` (readable lines) or `json` (one JSON object per line, for log collectors). See [development.md](development.md#logging) |
| `METRICS_PORT` | not set | Port for the Prometheus metrics (`/metrics`); not set = no metrics server. Docker sets `9100`. See [development.md](development.md#metrics) |
| `ALLOW_DELETE` | `false` | Enables document deletion for the signed-in user |
| `AUTH_ENABLED` | `true` | Requires login; `false` only for local development (a warning is logged) |
| `APP_PASSWORD` | — (required when auth is on) | Login password |
| `SESSION_SECRET` | — (required when auth is on) | Signs the session cookie; at least 32 characters, never shared |
| `SESSION_HOURS` | `12` | Session length; after it the password is asked again |
| `COOKIE_SECURE` | `false` | `true` sends the cookie over HTTPS only; keep `false` on `http://localhost` or the login will not stick |
| `LLM_MODE` | `gemini` | `fake` replaces Gemini with a fake answer for load tests; **never in production**. See [Fake LLM mode](#fake-llm-mode) |
| `FAKE_LLM_DELAY_SECONDS` | `3` | Fake mode: wait before a fake answer |
| `FAKE_LLM_ERROR_RATE` | `0` | Fake mode: share of requests (0–1) that end with a fake error |
| `FAKE_LLM_ERROR_KIND` | `mixed` | Fake mode: `timeout`, `connection` or `mixed` (half each) |
| `GRAFANA_ADMIN_PASSWORD` | — (required for the monitoring profile) | Docker only: Grafana's `admin` password. Read only on Grafana's first start; see [Monitoring](#monitoring) |

Relative paths are resolved from the project root, so the same values work in Docker (`/app`) and locally.

### Authentication

Generate the secret once and put it in `.env` (not in `.env.example`, which is in git):

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

`.env` values need no quotes. Avoid spaces, `#` and quotes in the password so it is read the same way locally and by
Docker. Changing `SESSION_SECRET` signs everyone out. How the login and the cookie work: [api.md](api.md#authentication).

### Fake LLM mode

`LLM_MODE=fake` (`services/fake_llm.py`) is for load tests and trying the app without spending the Gemini quota. Only
the Gemini call changes; search, reranker, thresholds, logs and error handling run for real.

- Answers start with `[SAHTE CEVAP]` and quote the first retrieved chunk; sources are the real ones.
- Each answer waits `FAKE_LLM_DELAY_SECONDS`. A share of requests (`FAKE_LLM_ERROR_RATE`) fails like Gemini would:
  `timeout` waits `llm_timeout_seconds × llm_max_attempts` (40 s by default) and returns `504`; `connection` returns
  `503` at once.
- No Gemini client is created, so `GEMINI_API_KEY` is not needed. Token usage is estimated and shown in the answer but
  not written to the counter, and the token limit is not checked.
- A `WARNING` is logged at startup and `GET /health/ready` returns `"llm_mode": "fake"`.

### Settings kept in code

These live in `core/settings.py` with defaults and are intentionally not in `.env.example`:

| Setting | Default | Why it is not in `.env` |
|---|---|---|
| `embedding_model` | `intfloat/multilingual-e5-base` | Changing it requires rebuilding the database |
| `collection_name` | `langchain` | Tied to the existing database |
| `chunk_size` / `chunk_overlap` | `1200` / `300` | Changing them requires rebuilding the database |
| `chunking_strategy` | `page` | How PDFs are split (`services/ingestion.py` `CHUNKING_STRATEGIES`). Must match the strategy the database was built with, otherwise new uploads are split differently from the rest |
| `retrieval_k` | `3` | Chunks sent to Gemini; should be measured with the eval scripts |
| `score_threshold` | `0.72` | e5 similarity threshold, applied before the reranker; should be measured with the eval scripts |
| `reranker_enabled` | `true` | Reranks the candidates with a cross-encoder; when `false`, only `retrieval_k` chunks are retrieved in vector order |
| `reranker_model` | `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` | Should be measured with the eval scripts |
| `rerank_candidate_k` | `10` | Candidates retrieved for the reranker; more candidates are slower (15: about 3.7 s per question on CPU) |
| `llm_thinking_budget` | not set | Gemini thinking budget in tokens: not set = model default (dynamic), `-1` dynamic, `0` off, `N` upper limit. Lowers latency and token use but may change answer quality; measure end to end before changing. For a quick test: `$env:LLM_THINKING_BUDGET = "0"` before `uvicorn main:app` |
| `llm_timeout_seconds` | `20` | Timeout for each Gemini attempt (the library has none by default) |
| `llm_max_attempts` | `2` | Total Gemini attempts, `1` = no retry (the library default is 6). Worst case wait ≈ attempts × timeout. After the last attempt the API returns `504` (timeout) or `503` (quota, server or connection error), see [api.md](api.md#errors) |
| `circuit_failure_threshold` | `3` | Consecutive temporary Gemini errors (timeout, connection, server, quota) that open the circuit breaker, see [development.md](development.md#circuit-breaker) |
| `circuit_open_seconds` | `40` | How long the circuit stays open (questions get `503` at once, Gemini is not called) before one trial question is let through |
| `rerank_score_threshold` | `-2.0` | If the best reranker score of the chunks that passed `score_threshold` is below this, Gemini is not called. Raw model score; measured with `eval/evaluate_negative.py`, re-measure when the model changes |
| `max_upload_mb` | `20` | Must match the frontend (`page.tsx`) |
| `max_question_length` | `500` | Must match the frontend (`ChatArea.tsx`) |
| `upload_dir` | `uploaded_pdfs` | Tied to the Docker bind mount |

### Startup checks

The app refuses to start if `GEMINI_API_KEY` is missing (unless `LLM_MODE=fake`) or `CHROMA_DIR` does not contain a ChromaDB
(`chroma.sqlite3`). It never creates an empty database by itself. With `AUTH_ENABLED=true` it also refuses to start if
`APP_PASSWORD` or `SESSION_SECRET` is missing, before loading the models, so a forgotten setting never leaves the app
open. An invalid value (e.g. `TOKEN_LIMIT=abc`, `TOKEN_WINDOW_HOURS=5`, `LOG_LEVEL=VERBOSE`, `LOG_FORMAT=xml`, a `SESSION_SECRET` shorter
than 32 characters, `METRICS_PORT=70000`, `CIRCUIT_OPEN_SECONDS=0`) also stops the app at startup. So does a `METRICS_PORT` that is already in
use, so the app never runs without metrics unnoticed.

After loading the models, the app runs one search and one rerank with a fixed question (`WARM_UP_QUESTION` in
`services/query.py`) so the first real question does not pay for model initialization and building the search index
(about 15 s measured on the first question in Docker). Gemini is not called and no tokens are used. If the warm-up
fails, the app does not start.

## ChromaDB

The app needs an existing ChromaDB folder (`CHROMA_DIR`) and never creates one by itself: with a wrong `CHROMA_DIR` it
would otherwise start with an empty database and answer every question with "no information". Database folders and
`uploaded_pdfs/` are not in git.

### Building a database

`scripts/build_db.py` builds a database from the PDFs into a **new** folder:

```bash
python scripts/build_db.py --target chroma_db_new                    # from uploaded_pdfs/
python scripts/build_db.py --target chroma_db_new --allow-download   # new machine: also downloads the models
python scripts/build_db.py --target chroma_db_new --allow-empty      # no documents yet: empty database
```

| Option | Default | |
|---|---|---|
| `--target` | required | New database folder. If it (or a leftover `<target>.partial`) exists, the script stops; nothing is overwritten |
| `--pdf-dir` | `upload_dir` (`uploaded_pdfs`) | PDF folder |
| `--chunking` | `chunking_strategy` (`page`) | Chunking strategy |
| `--allow-download` | off | Download missing models (e5 and the reranker) from HuggingFace. Without it the script runs offline and stops with a clear error if a model is not cached |
| `--allow-empty` | off | Build an empty database when the PDF folder is empty or missing; PDFs are then uploaded in the app. Has no effect when there are PDFs (the script says so) |
| `--manifest` | `eval/results/<target>_build.json` | Build record (see below) |

The PDFs go through the app's own code (`services/ingestion.py` `prepare_chunks` / `process_pdf`), with the same
embedding model, collection and Chroma settings. Steps:

1. **Checks:** the target must not exist, the PDF folder must contain PDFs (unless `--allow-empty`), no two PDFs may
   have the same content (the app also rejects that with `409`), and the target must not be `CHROMA_DIR`.
2. **Chunking** without embedding: chunk counts and lengths are printed; chunks over e5's 512-token limit are reported
   as a warning (their end is not embedded).
3. **Build** into `<target>.partial`, with progress and estimated time left.
4. **Verification** on a copy: count, ids, texts and metadata match the planned chunks, stored vectors match the model,
   every chunk is searchable, distance metric is `l2`. If anything fails, the script stops and leaves `<target>.partial`
   for inspection; the target is not created.
5. **Finish:** `<target>.partial` is renamed to `<target>`, the manifest is written, and the built PDFs are listed.

The app's database (`CHROMA_DIR`) is fingerprinted before and after the run and must be unchanged. Rebuilding the
current database with the default options reproduces it exactly (checked on 2026-11-07: same 638 chunks, ids, texts and
metadata, identical evaluation results). Building the 4 PDFs took about 9 minutes on CPU.

The **manifest** is a JSON record of the build: date, target, PDFs (name, hash, pages, chunks), chunking strategy and
sizes, model, chunk and token statistics, verification results, timings and library versions.

### Switching the app to a new database

The script never changes which database the app uses. To switch, set `CHROMA_DIR=<target>` in `.env` and restart the
app (in Docker, recreate the container). Keep the old folder until the new one is checked; switching back is the same
step. The new database contains only the PDFs in the PDF folder, which the app keeps in sync with uploads and deletions;
the script lists the PDFs it built so the list can be compared before switching.

## Frontend settings (`rag-frontend/.env.local`)

Optional. Copy `rag-frontend/.env.local.example` to `rag-frontend/.env.local`:

```
NEXT_PUBLIC_API_URL=http://localhost:8000
```

If the file is missing, `http://localhost:8000` is used. The value is embedded at build time, so restart the dev
server after changing it.

Use the same host name for the frontend and the backend: open the app at `http://localhost:3000` and keep
`localhost` here. Browsers treat `localhost` and `127.0.0.1` as different sites and do not send the `SameSite=Lax`
session cookie between them; the login then seems to work, but every following request returns `401` and the login
screen comes back.

## Docker

There are two compose files:

| File | Role |
|---|---|
| `docker-compose.yml` | Production base: the code is inside the image, no `--reload`, JSON logs, runs as the non-root user `appuser`. Only the data is mounted from the project folder: the database (`CHROMA_DIR`), `uploaded_pdfs/` and `data/` (token counter), plus the `hf_cache` model volume **read-only** |
| `docker-compose.override.yml` | Development additions: the whole project folder mounted at `/app`, `--reload`, text logs, `hf_cache` writable (for downloading models) |

`docker compose up` reads both files automatically, so day-to-day use runs the development setup. To run the
production setup, name the base file explicitly (the override is then not read):

```bash
docker compose up -d                                    # development (both files)
docker compose -f docker-compose.yml up -d --build      # production (code from the image; rebuild after code changes)
docker compose config                                   # show the merged configuration
```

The database mount uses `CHROMA_DIR` from `.env` (Compose reads `.env` for `${...}` in the compose file too), so
changing `CHROMA_DIR` also changes the mount. Only relative paths are supported there. The token counter is mounted as
the `data/` folder, not as a single file, because SQLite writes a temporary file next to it.

**CPU threads.** The container is limited to `cpus: 2`. `OMP_NUM_THREADS` (default `1`, set it in `.env`) is the
number of threads torch uses for one request's embedding and reranking. It applies per request, so simultaneous
requests use users × `OMP_NUM_THREADS` threads. In the load test ([development.md](development.md#load-test)), `2`
halved throughput at 4 users; `1` doubled it and a question used half the CPU time, while a single user is ~2 s
slower. It has no effect when running without Docker.

**Non-root user.** The app runs as `appuser` (uid 1000). It can read the code but not change it, and writes only to
the mounted data folders (and to the model cache in the development setup). On Windows, Docker Desktop lets it write to
the mounted project folders. On a Linux server the data folders must be owned by uid 1000. The model volume created
before this change was owned by root; give it to `appuser` once (files are not deleted or downloaded again):

```bash
docker run --rm -v enterprise_ai_hf_cache:/models alpine chown -R 1000:1000 /models
```

**Shutdown.** On `docker compose stop`/`down` the app stops accepting requests and waits up to 110 s for running
questions and uploads to finish (`--timeout-graceful-shutdown`); Docker waits 120 s (`stop_grace_period`) before
killing the container. With nothing running it stops in a second or two. An upload that is still running after that
is cut off; a killed process cannot roll back, so its chunks may stay in the database (see the cleanup item in
`notes2.md`, Faz 2).

**Restart.** In `docker-compose.yml` every service has `restart: unless-stopped`: after a crash or a server reboot
Docker starts the container again, unless it was stopped by hand (`stop`/`down`). The development override sets
`restart: "no"`, so locally the containers do not start by themselves when the computer starts. A container marked
`unhealthy` by the healthcheck is not restarted by Compose (the healthcheck is only a label).

**Log size.** Docker keeps each container's output in a file that grows without limit by default. Every service uses
the `json-file` driver with `max-size: 10m` and `max-file: 5`: at most 50 MB per container, the oldest file is
deleted first. `docker compose logs` shows only what is kept.

Both settings apply only after the container is recreated (`docker compose up -d --force-recreate`). To check:

```bash
docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' meb_rag_backend    # development: no · production: unless-stopped
docker inspect -f '{{json .HostConfig.LogConfig}}' meb_rag_backend        # {"Type":"json-file","Config":{"max-file":"5","max-size":"10m"}}
```

**Metrics port.** `docker-compose.yml` sets `METRICS_PORT=9100` but does not publish the port: `/metrics` has no
login, so in production only a Prometheus container on the same Docker network reads it (`rag-backend:9100`). The
development override publishes it on `127.0.0.1:9100` only. See [development.md](development.md#metrics).

`.env` is read when the container is created. After changing it, recreate the container:

```bash
docker compose up -d --force-recreate
```

### Monitoring

Prometheus (collects and stores the metrics) and Grafana (dashboard) are in the compose file under the `monitoring`
profile, so a plain `docker compose up` starts only the backend:

```bash
docker compose --profile monitoring up -d       # backend + Prometheus + Grafana
docker compose --profile monitoring down        # without --profile, Prometheus and Grafana keep running
```

| Service | Address | Notes |
|---|---|---|
| Grafana | `http://localhost:3001` | User `admin`, password `GRAFANA_ADMIN_PASSWORD`. Dashboard: Dashboards → RAG → RAG Backend (`/d/rag-backend`) |
| Prometheus | `http://localhost:9090` | Development setup only (not published in production, no login). Status → Target health shows whether the backend is reachable; the query page runs PromQL |

- **Password.** Grafana does not start if `GRAFANA_ADMIN_PASSWORD` is empty (the backend is not affected). It is read
  only on the first start, when the `grafana_data` volume is empty: changing it in `.env` later does not change the
  password; change it in Grafana (Profile → Change password). Do not use `$` in it (Compose reads it as a variable).
- **Data.** Prometheus keeps 15 days in the `prometheus_data` volume, Grafana its account and sessions in
  `grafana_data`. Both survive `down`; `down -v` deletes them (and the model cache).
- **Memory.** Limits: Prometheus 256 MB, Grafana 192 MB. With WSL at 3 GB and the backend at 2.5 GB, avoid running a
  load test and a large upload while monitoring is on.
- **Images.** `prom/prometheus:v3.13.5` (LTS) and `grafana/grafana:13.3.1` are pinned in `docker-compose.yml` and
  updated through Dependabot PRs (Prometheus: patch only; see `docs/development.md#dependency-updates`). Grafana's
  image is about 500 MB on disk.
- Configuration is in `monitoring/` (see [development.md](development.md#monitoring-prometheus--grafana)).

### Model cache

The embedding and reranker models (about 1.6 GB) are stored in the named volume `hf_cache`, mounted at `/models`
(`HF_HOME=/models`). It lives in Docker, not in the project folder, and survives container rebuilds.

The container runs with `HF_HUB_OFFLINE=1`: models are read only from the volume and no requests are sent to
HuggingFace at startup, so the app also starts without internet. When the volume is empty (first setup, after
`docker volume rm`, or after changing a model) the models cannot be downloaded and the app does not start.

On a first setup, build the database inside the container so the models are downloaded into the volume:

```bash
docker compose run --rm rag-backend python scripts/build_db.py --target chroma_db_new --allow-download
```

`--allow-download` turns `HF_HUB_OFFLINE` off for that run only; the app itself stays offline. In the development setup
the project folder is mounted at `/app`, so the database and the manifest are written to the project folder on the
host (run this command with both compose files, as above, not with `-f docker-compose.yml`). Then set
`CHROMA_DIR=chroma_db_new` in `.env` and start the app. If only a model changed and no database needs to be built, set
`HF_HUB_OFFLINE=0` in `docker-compose.yml`, start once, then set it back to `1`.

The container is limited to 2.5 GB RAM and 2 CPUs. With both models loaded the app uses about 1.2–1.6 GB (at most
about 1.9 GB while answering and embedding an upload; measured locally), and reranking is slower than on an
unrestricted CPU. The memory limit must stay below the memory of Docker's VM (on Windows, `memory` in `.wslconfig`),
otherwise it has no effect.
