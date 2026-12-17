# SOCoPilot

**AI SIEM Alert Triage & False Positive Reducer**

Enterprise-grade SOC platform foundation for ingesting SIEM alerts, enriching with threat intelligence, AI classification, MITRE ATT&CK mapping, and analyst-ready triage reports.

This repository is linked to GitHub:

- `https://github.com/gm-prog/socopilot.git`

---

## Status Summary

- Backend: FastAPI app, authentication, alert ingest, normalization, deduplication, Celery tasks, and health endpoints.
- Frontend: React + TypeScript console (Vite, Zustand, zod). `/ops` is a live, read-only
  operational console: real-time WebSocket alert feed, filtering/search, and
  enrichment-result inspection; analyst workflow actions (lifecycle changes, notes) are
  not yet wired into this view. The `/alerts` and `/console` pages are design mockups
  with sample data.
- Docker: `docker/docker-compose.yml` is the authoritative stack. It is organised
  into **optional service profiles** so a reproducible core environment does not
  require an AI model download:
  - default profile: `postgres` (pgvector/pg16 image), `redis`, `api`, `nginx`
    (serves a prebuilt `frontend/dist`), `opensearch`
  - `ai` profile: `ollama`, `ollama-pull`
  - `workers` profile: `worker-ingest`, `worker-processing`, `worker-enrichment`,
    `celery-beat`
  - `monitoring` profile: `prometheus`, `grafana`
  A separate minimal root `docker-compose.yml` defines only `redis`, `postgres`,
  and `api`.
- GitHub CI: `.github/workflows/ci.yml` runs frontend lint/typecheck/tests/build and
  backend pytest plus worker DB-session, Alembic-migration, and enrichment
  recovery/migration suites, with an informational real-broker step marked
  `continue-on-error: true` (a green run does not validate that step).
  - Semantic search: the typed `alert_embeddings.embedding_v` column (pgvector) is
    additive — the JSONB `vector` column stays the canonical stored representation —
    and the retrieval path is chosen per tenant from the tenant's readiness
    (`no_matches` when the tenant holds no embedding, `index_not_ready` when its
    embeddings all belong to another vector space, `legacy_jsonb` while a
    current-profile row still lacks its typed vector, `sql_exact` once the tenant is
    fully converted). Converting the existing rows is an
    **operator step**: `backend/scripts/backfill_typed_vectors.py`, documented in
    `docs/typed-vector-backfill-runbook.md`. It is dry-run by default, converts the
    numbers that are already stored, and never calls an embedding provider. A
    mutating run (`--apply`) requires an explicit `--report` path: the report is the
    per-batch checkpoint, the hand-over to `--resume-from` and the audit trail of
    what was written. No
    production, staging or persistent database has been converted by it, and it does
    not establish production readiness.

> Current maturity: active development. Functional for local development after dependency setup, but not production-ready or entirely consistent across documentation.

---

## What Works

- Backend API uses FastAPI, SQLAlchemy Async, Alembic migrations, and Celery.
- Frontend uses Vite, React, TypeScript, Zustand, and API client integration.
- GitHub Actions configuration exists for CI.
- Dev scripts exist, but several reference services that no longer exist (see "Where the Project Is Fragile").

## Where the Project Is Fragile

- `docker/docker-compose.yml` is the authoritative stack. It now carries optional
  service profiles (see above), so the documentation and the Compose file agree
  on which services exist. Flower is still not part of the stack: there is no
  Compose service for it and no script probes it.
- Backend tests require the declared dependencies (`pip install -r backend/requirements.txt`, which includes the mandatory `pgvector` client package) and a PostgreSQL server with the `vector` extension (provided by the `pgvector/pgvector:pg16` image); database-backed suites are skipped unless `TEST_DATABASE_URL` is set.
- Other existing documentation still overstates parts of the running stack; this README reflects the inspected Compose configuration.
- `scripts/dev.ps1` and `scripts/verify.ps1` have been repaired (they previously
  referenced the non-existent `worker`, `frontend` and `ollama-init` services and
  probed a Flower endpoint that nothing serves). The `Makefile` still contains
  pre-existing references to the non-existent `worker` service and still omits
  `--env-file .env`; it was left untouched because it is outside the scope of
  this change.
- The Ollama storage bind mount (`/mnt/c/Users/deysa/.ollama:/root/.ollama`) is
  a host-specific path. It is deliberately unchanged so the models already on the
  developer's disk do not appear to be missing — but it is not portable to
  another machine, and that is a tracked follow-up.
- Production readiness is not established: no TLS, secrets management, scaling, or hardened deployment docs. The `monitoring` profile does not change that: it gives local development an application-level scrape and two dashboards, nothing more.

---

## Quick Start

### Prerequisites

- Docker Desktop or Docker Engine + **Docker Compose v2.24.0 or later**
  (`docker/docker-compose.yml` uses the long `env_file` syntax with
  `required: false`; that syntax arrived with compose-go v2.0.0-beta.3, which
  ships in Docker Compose v2.24.0. Older Compose builds reject the file.)
  `scripts/smoke_monitoring.py` checks this version before it starts anything.
- Node.js 20+ for frontend development
- Python 3.12 for backend dev/test
- 8 GB+ RAM recommended for model support

### 1. Prepare environment

Two environment files are needed. The root `.env` is the canonical application
configuration; the Grafana file holds Grafana-only credentials and reaches
**only** the Grafana container.

```powershell
cd <repository-root>
copy .env.example .env
copy docker/grafana.env.example docker/grafana.env
```

The second file is only needed for the `monitoring` profile. `scripts/dev.ps1`
creates either file from its example when it does not exist and **never
overwrites an existing one**.

`CORS_ORIGINS` is the browser-origin allowlist used by both HTTP CORS
middleware and WebSocket Origin validation. It must be a JSON array of exact
origins, including the scheme and port where applicable; do not use `*` or
comma-separated values. The example in the root `.env.example` is commented
out so local development keeps the configured localhost defaults.

**Grafana credentials are isolated.** `GF_SECURITY_ADMIN_USER` and
`GF_SECURITY_ADMIN_PASSWORD` do not belong in the root `.env`: every service
that reads that file would receive them. They live in `docker/grafana.env`,
which only the `grafana` service declares as an `env_file`.
`docker/grafana.env` is git-ignored; `docker/grafana.env.example` is tracked
and contains placeholders only.

**Stale credentials are detected, not silently migrated.** If the root `.env`
still carries an active `GF_SECURITY_ADMIN_USER` or `GF_SECURITY_ADMIN_PASSWORD`
assignment, `scripts/dev.ps1` refuses to start and prints **only the key
names**, never their values. It does not rewrite, truncate or regenerate the
root `.env`; moving the values is a deliberate manual step.

Where environment files are read:

- Backend run directly on the host: the settings loader searches parent
  directories for `.env`, so the repository-root `.env` (created from
  `.env.example` above, and by `scripts/dev.ps1`) or the process environment
  is used.
- Compose stack (`docker/docker-compose.yml`): `api`, `worker-ingest`,
  `worker-processing`, `worker-enrichment`, and `celery-beat` declare
  `env_file: ../.env`. Compose resolves that path relative to the project
  directory (the directory of the first `-f` Compose file), so `../.env` is
  the **repository-root** `.env`. These five services receive variables from
  that file. `postgres`, `redis`, `ollama`, `nginx`, `opensearch`,
  `prometheus` and `grafana` do not declare the root `env_file`.
  `grafana` declares `env_file: ./grafana.env` and nothing else does.
- Compose interpolation (`${VAR}` substitutions in the Compose model) is a
  separate mechanism from `env_file`. Every command below passes
  `--env-file .env` explicitly, from the repository root, so the result never
  depends on the shell's working directory.

### 2. Start the stack

All commands run **from the repository root** and pass an explicit root
interpolation file.

**Core API plus monitoring** — no Ollama, no embedding model, no workers:

```bash
docker compose \
  --project-name socopilot-core \
  --env-file .env \
  -f docker/docker-compose.yml \
  --profile monitoring \
  up -d api prometheus grafana
```

Expects `postgres`, `redis`, `api`, `prometheus`, `grafana`.

**Full application stack** (all profile-less services plus Ollama, the model
pull and every worker):

```bash
docker compose \
  --project-name socopilot \
  --env-file .env \
  -f docker/docker-compose.yml \
  --profile ai \
  --profile workers \
  up -d
```

`opensearch` stays in the default profile and starts with this command.

> **`--profile workers` requires `--profile ai`.** `worker-processing` embeds
> through Ollama and keeps a required `depends_on` on `ollama` and
> `ollama-pull`. Compose refuses to start a service whose required dependency
> belongs to a profile that is not active, so `--profile workers` on its own
> fails with
> `service "ollama" is required by "worker-processing" but is disabled`.
> Always pass both flags together, as above. The core stack needs neither.
>
> Naming a service on the command line activates only the profile that
> carries **that** service; it never activates the profile of a dependency.
> Naming `worker-processing` alone therefore still leaves `ollama` in the
> inactive `ai` profile and the start fails with the same message.

**Full application plus monitoring:**

```bash
docker compose \
  --project-name socopilot \
  --env-file .env \
  -f docker/docker-compose.yml \
  --profile ai \
  --profile workers \
  --profile monitoring \
  up -d
```

**Render the Compose model without starting anything:**

```bash
docker compose \
  --env-file .env \
  -f docker/docker-compose.yml \
  config --quiet
```

`scripts/dev.ps1` wraps these: `.\scripts\dev.ps1` starts the full development
stack, `.\scripts\dev.ps1 -Core` starts the core API only, and
`.\scripts\dev.ps1 -Core -Monitoring` starts the core API plus monitoring
without activating the `ai` profile, so no model is ever downloaded on that
path.

To run the backend directly on the host against PostgreSQL published on
`127.0.0.1:5432`, set `POSTGRES_HOST=localhost` in the repository-root `.env`.
The `.env.example` default `postgres` resolves only inside the Docker Compose
network.

### 3. Verify the stack

`scripts\verify.ps1` checks each subsystem separately and does not pretend
that optional services always exist:

- **API process liveness** — `GET /metrics` must answer HTTP 200.
- **PostgreSQL health** — `pg_isready` inside the `postgres` container. This
  check is **required**: a failure is reported as a failure, not as a warning.
- **Redis health** — `redis-cli ping` inside the `redis` container. Also
  **required**.
- **Celery availability** — a real `celery inspect --json ping` against a
  worker container that is actually running. In the full mode **every**
  queue consumer has to be running **and** has to answer the ping *as its
  own node* with `ok: pong` (`celery@worker-ingest`, `celery@worker-processing`,
  `celery@worker-enrichment`), because a reply from one worker says
  nothing about the other two. The API's own health check is weaker — it
  only asks *whether* a worker answered — so the deployment check is the
  stricter one.

  The check reads the **JSON** answer of Celery, not its terminal output:

  ```json
  {"celery@worker-ingest": {"ok": "pong"}, "celery@worker-processing": {"ok": "pong"}}
  ```

  That is deliberate. The human-readable output of `celery inspect` is
  *terminal* output — a header with the status of the node, the reply on
  a line of its own and a summary of the nodes that are online:

  ```
  ->  celery@worker-ingest: OK
          pong
  ```

  It is formatted and coloured by the CLI and its exact shape is not a
  contract, so a parser that reads it is a parser of an accident. The
  full mode therefore fails when a required node is absent from the
  reply, when a required node answers with anything other than
  `ok: pong`, when the command exits unsuccessfully, and when the output
  is empty, malformed or not a JSON object of node replies.
- **Overall API readiness** — the actual status and JSON body of
  `GET /api/v1/health` and `GET /api/v1/ready`.
- **Monitoring health** — optional; only checked with `-Monitoring`.

`celery-beat` is **not** part of the readiness contract, and that is a
deliberate decision: it is a *scheduler*, not a queue consumer — it
publishes the periodic reconciliation sweep, consumes nothing, never
answers a Celery ping and cannot make a request succeed or fail. Without
it, the reconciliation sweep falls back to duplicate dispatches (event
replay) and acks-late redelivery
(`backend/app/workers/celery_app.py`). The script reports whether the
beat container is up, so an operator sees it, but a missing beat
container does not fail the verification.

**Pass the project name that you actually started.** Every probe in the
script is scoped to the selected Compose project: the published host ports
are resolved with `docker compose --project-name <name> port <service>
<container-port>`, so another stack that happens to listen on port 8000 can
never make this project pass. The script's default is `socopilot`, which
matches the "full application stack" command above; if you started the core
plus monitoring stack under `socopilot-core`, run

```powershell
.\scripts\verify.ps1 -Core -Monitoring -ProjectName socopilot-core
```

`/api/v1/health` checks the database, Redis **and** Celery. Without the
`workers` profile it answers HTTP 503 with `checks.celery` reporting an error
and `status` = `down`. That is the honest answer for a core-only stack:
`verify.ps1` reports the celery condition explicitly and does **not** call
the application ready. It also does not disguise the 503 as readiness by
probing a different endpoint. The script enforces the full contract of both
endpoints:

- every subsystem `ok` → `status` = `ok` **and** HTTP 200;
- Celery unavailable while database and Redis are `ok` → `status` = `down`
  **and** HTTP 503 (the core-only contract).

Any deviation from that contract is a **failure**, so the script exits
non-zero; a core-only stack is never reported as ready.

### The exit code of `verify.ps1` is a contract

The verification has two modes, and they do not accept the same stack:

| | `-Core` | full (default) |
|---|---|---|
| PostgreSQL and Redis healthy | required | required |
| a Celery worker is running | optional | **required** |
| **every** queue consumer (`worker-ingest`, `worker-processing`, `worker-enrichment`) is running | optional | **required** |
| **every** queue consumer answers `celery inspect ping` as its own node | optional | **required** |
| the API answers HTTP 503 / `status=down` | accepted (core-only) | **a failure** |
| a Celery readiness error | accepted (core-only) | **a failure** |
| exit code | `0` when the core path is healthy | `0` only when the whole stack is ready |

In `-Core` mode a missing worker is a warning and the HTTP 503 of the
core-only contract is accepted, because the `workers` profile is not part of
the core stack. The summary then says so explicitly: it reports that the
**core checks passed** and that **the application is NOT fully ready**. In
the full mode the same situation is a **failure**, and the script exits
non-zero — a stack without a worker is not a ready stack, and the exit code
is what a script or a CI job reads.

A *partial* fleet is a failure in the full mode as well. Each of the three
workers consumes exactly one queue (`-Q ingest`, `-Q processing`,
`-Q enrichment`), so a missing consumer is a missing capability: the API
keeps answering `/metrics` and `/api/v1/health` while a queue has nobody
on it. The full mode therefore requires all three of them to be running
**and** to answer the ping as their own node.

The contract is executable: `scripts/tests/verify_contract.tests.ps1` runs the
real `verify.ps1` in a real PowerShell runtime with a stub `docker` and a stub
HTTP endpoint, and asserts the exit code and the output of twenty-one
scenarios: the core mode (healthy and broken datastores, a partial fleet
that the core mode still accepts, and a warning-prefixed `docker compose
port` answer whose warning must not replace the published mapping), and the
full mode with the whole fleet, with no worker at all, with only one of the
three workers answering, with each worker missing from the reply, with each
worker answering with an error instead of `ok: pong`, and with an answer
that is empty or broken JSON. The stub of
`docker` answers with the JSON that Celery really writes and **refuses** a
ping that does not ask for `--json`, so the harness proves that the
verification speaks the contract of the CLI and not a line that Celery never
prints. The harness fails closed: a scenario that cannot run is a failure,
and a skipped scenario is a failure too, so a green job always means that
every scenario really ran. CI runs it in the
`PowerShell verification contract` job:

```powershell
pwsh -NoProfile -File scripts/tests/verify_contract.tests.ps1
```

### 4. Smoke-test the monitoring path

`scripts/smoke_monitoring.py` starts the core API plus monitoring in an
**isolated** Compose project (`socopilot-d1-smoke-<suffix>`), proves that
PostgreSQL, Redis, the API, Prometheus and Grafana come up, that the
`up{job="socopilot-api"}` target is scraped, that the request counter of the
verified health route really grows with generated traffic, that both
dashboards load and that all six dashboard PromQL expressions execute
through the Grafana datasource proxy — and that **no Ollama, model-pull or
worker container was ever created**. It then removes only its own project,
without deleting any volume.

```bash
python scripts/smoke_monitoring.py
```

`--timeout` is the deadline of **every** stage, not a global budget: each
stage gets its own finite allowance, every subprocess, HTTP request, sleep
and polling loop inside it is bounded by the time that is left, and a result
that arrives after the deadline is rejected. The value must be a finite
number greater than zero; zero, negative, `nan` and `inf` are refused
outright. When a stage runs out of time, the run fails and names the stage.

The run refuses to start on an unsupported Docker Compose: v2.24.0 or later
is required, because the Compose model uses the long `env_file` syntax with
`required: false`.

The Grafana credentials are read from the **resolved Compose model**
(`docker compose config --format json`), not from a hand-written dotenv
parser, so the values it authenticates with are exactly the ones the
container receives. The values are never printed, and every diagnostic,
Compose output, HTTP body and exception message is redacted.

It requires a free set of host ports (5432, 6379, 8000, 9090, 3001); if one is
occupied it fails safely and never stops the process that owns it.

It only ever creates and removes a Compose project of its own. The project
name is always unique: `--project` is a **prefix** and a per-invocation
suffix is appended (`socopilot-d1-smoke-<pid>-<suffix>` by default), so two
concurrent runs never share a project and a user-supplied prefix can never
collide with a development stack such as `socopilot-core`. There is no
option to select an exact project name: the named volumes are never deleted,
so an exact name would let two runs share retained state. `--api-image` is
independent of the generated project name and may point at a local prebuilt
image (used with `--skip-api-build`). The teardown is
armed only once the startup is actually attempted, and it runs `down`
**without** `--volumes`, so the named volumes survive. A failed teardown is
reported as a failed run rather than as success, and it prints the exact
recovery command: it is built from the same helper as the automatic teardown,
so the two can never disagree, it carries the monitoring profile (without it
`down` would leave Prometheus and Grafana running) and it never carries
`--volumes`. Every argument of that command is shell-quoted, so a path with
a space stays a single argument when the command is pasted into a shell.

The inventory of the preserved volumes is **best effort**: when the listing
itself fails, the run says that the inventory is unknown instead of
presenting a partial list, and the inventory never changes the result of the
teardown.

Every HTTP call it makes is a **direct** connection: an ambient
`HTTP_PROXY`/`HTTPS_PROXY` environment variable can never intercept the
Grafana credentials, and a redirect is never followed, so the `Authorization`
header can not be forwarded to another origin.

Every HTTP call is bounded by **one absolute deadline**, not by a socket
timeout: the timeout of the connection, of the request and of every single
read of the status line, the headers and the body is recomputed from the time
that is left in the stage. A socket timeout alone would only bound one read,
and a server that answers one byte at a time would keep the request alive far
beyond the deadline. A result that arrives after the deadline is never
accepted.

Every diagnostic, Compose output, HTTP body and exception message is
redacted twice: every credential value this run knows about is removed
literally, and every assignment of a sensitive environment key (`GF_*`,
`*PASSWORD`, `*SECRET*KEY`, `*TOKEN`, `*API_KEY`, …) is masked even when the
value was never registered. The second layer matters for the Compose
preflight, which fails **before** the resolved model — and with it the
credentials — is known.

The key based redaction **fails closed**. A value that cannot be delimited
— an unterminated quote, or an unquoted value that contains spaces — is
masked to the end of its line, because a redaction that stopped at the
first whitespace would mask the first word of the secret and leave the
rest of it in the output.

The raw output of a failed Compose command is **never** printed. Every
Compose command resolves the environment files before it does anything
else, and a file it cannot parse is echoed back *with its content*, so
the failure reports the stage, the category of the command and the exit
code — and says that the raw output was suppressed because it may
contain credentials. For the same reason only the stdout of
`compose logs` — the output of the containers — is printed, never its
stderr, which is where Compose itself reports an unreadable environment
file.

### 5. Run frontend locally

```powershell
cd frontend
npm install
npm run dev
```

---

## Testing

### Backend

```powershell
cd backend
pip install -r requirements.txt
pytest -q
```

### Frontend

```powershell
cd frontend
npm install
npm run lint
npm run test
```

### Infrastructure (Stage D1 static checks)

```bash
pip install pytest pytest-asyncio pyyaml promql-parser
python -m pytest -q tests/test_stage_d1_infra.py
```

These are static checks: they read the Compose model, the tracked environment
examples, the Grafana provisioning, the Prometheus configuration and the two
startup scripts. They start no container and touch no database.

The **exit code** of `scripts/verify.ps1` is verified in a real PowerShell
runtime, not with a mirror of its logic:

```powershell
pwsh -NoProfile -File scripts/tests/verify_contract.tests.ps1
```

The Compose *schema* is checked separately, with the Docker CLI, because CI
deliberately does not run Docker at all:

```bash
docker compose --env-file .env -f docker/docker-compose.yml config --quiet
```

---

## GitHub CI

CI is configured in `.github/workflows/ci.yml` with the following jobs:

- `frontend`: install dependencies, lint, typecheck (`npx tsc --noEmit`), run tests, and build.
- `backend`: install Python dependencies and run `pytest` against ephemeral
  `pgvector/pgvector:pg16` and Redis service containers, plus worker DB-session
  suites, an Alembic-migration step, enrichment recovery/migration/parity
  suites, and an informational real-broker integration step marked
  `continue-on-error: true` — a green run does not validate that step.
- `infra-static`: validates the Compose model against the official
  compose-spec JSON Schema (pinned to an exact upstream commit), parses every
  dashboard PromQL expression with `promql-parser` — a Rust-backed PromQL
  parser for Python; it is **not** the Go parser Prometheus itself uses —
  checks the Prometheus scrape configuration, and runs
  the Stage D1 static checks in `tests/test_stage_d1_infra.py`. The job starts
  **no container at all**: the Stage D1 brief forbids adding a Docker runtime
  CI job, so nothing in it shells out to `docker`. It downloads no embedding
  model and touches no database. Its checkout disables credential
  persistence (`persist-credentials: false`), because the job only reads
  tracked files; the other jobs are unchanged.
- `powershell-contract`: runs `scripts/tests/verify_contract.tests.ps1` with
  the PowerShell runtime of the runner (`pwsh`). The harness executes the
  real `scripts/verify.ps1` with a stub `docker` and a stub HTTP endpoint and
  asserts the exit code and the output of the twenty-one scenarios of the
  verification contract. The job starts **no container** and needs no Docker
  daemon.

This is a strong starting point; keep the workflow updated if the package manager or test commands change.

---

## Monitoring and observability — scope and limits

The `monitoring` profile gives the **application** a Prometheus scrape and two
Grafana dashboards. It is deliberately narrow:

- Prometheus scrapes exactly one target: `api:8000/metrics`, the exposition
  endpoint that `prometheus_fastapi_instrumentator` already exposed. No new
  application metric was invented for this.
- **Worker activity is not collected.** The only scrape target is the API
  container; the worker containers (`worker-ingest`, `worker-processing`,
  `worker-enrichment`, `celery-beat`) expose no endpoint that Prometheus
  scrapes, and no worker-metric aggregation exists. Aggregating worker
  metrics is deliberately out of scope for this stage.
- The two dashboards are the existing `socopilot-overview` and
  `socopilot-phase2` JSON files, with their existing six PromQL expressions.
- **No PostgreSQL exporter, no Pushgateway, no service or database
  observability.** There is no database-pressure monitoring here: nothing
  collects PostgreSQL metrics, so no panel shows them.
- **Phase 2 panels may legitimately be empty, and an empty panel proves
  nothing about enrichment.** The enrichment, IOC-extraction and dedup
  counters are incremented by worker code paths, and worker activity is not
  collected at all — so an empty panel may simply mean *no data was ever
  scraped*, not that no enrichment happened. A successful PromQL response
  with an empty result proves only that the expression executes.
- **No alert thresholds, no tenant-level labels.** No tenant UUID, alert ID,
  user ID or IOC value is ever used as a metric label.
- This is local-development observability. It does **not** establish
  production readiness.

---

## Recommended Improvements

1. ~~Repair the Compose environment setup~~ — done: the stack now reads the
   repository-root `.env`; the Grafana credentials are isolated in
   `docker/grafana.env`.
2. ~~Repair the stale helper scripts~~ — partially done: `scripts/dev.ps1` and
   `scripts/verify.ps1` are repaired. `scripts/rebuild-*.ps1` and the `Makefile`
   still reference services that do not exist and were left out of scope.
3. Add production deployment and secrets guidance.
4. Consolidate backend dependency management between `pyproject.toml` and `requirements.txt`.
5. Clean the git working tree before pushing or tagging releases.
6. Remove or regenerate the stale OpenAPI snapshots (`openapi.json`, `docker/openapi.json`, `docker/api.json`); contributor docs and issue templates already exist.
7. Make the Ollama storage path portable (today it is the host-specific
   `/mnt/c/Users/deysa/.ollama` bind mount).

---

## Project Structure

```
socopilot/
├── backend/           # FastAPI backend, DB models, API routes, Celery tasks
├── frontend/          # React dashboard, API client, UI components
├── docker/            # Compose files and Dockerfiles
├── infra/             # Grafana and Prometheus provisioning
├── scripts/           # Dev and verification scripts
├── docs/              # Architecture documentation
└── .github/           # GitHub Actions CI configuration
```

---

## Current Readiness

- Good for local development once dependencies are installed.
- Not yet a safe production release.
- Needs better documentation around actual service composition and dependency install.
- Requires cleanup of the working tree and verification of the GitHub CI workflow.

---

## License

No LICENSE file exists in the repository. A previous "Proprietary — internal
use" statement had no accompanying license document; licensing status is an
open maintainer decision.
