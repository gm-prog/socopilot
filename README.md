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
- Docker: `docker/docker-compose.yml` (full stack) defines `postgres` (pgvector/pg16
  image), `redis`, `ollama`, `api`, `worker-ingest`, `worker-processing`,
  `worker-enrichment`, `celery-beat`, `nginx` (serves a prebuilt `frontend/dist`), and
  `opensearch`. A separate minimal root `docker-compose.yml` defines only `redis`,
  `postgres`, and `api`.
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

- `docker/docker-compose.yml` is the authoritative stack (10 services including `ollama`, three queue workers, `celery-beat`, `nginx`, and `opensearch`); the documentation, not the Compose file, is what drifts. Prometheus, Grafana, and Flower are not started by any Compose file, although `infra/` contains their provisioning.
- Backend tests require the declared dependencies (`pip install -r backend/requirements.txt`, which includes the mandatory `pgvector` client package) and a PostgreSQL server with the `vector` extension (provided by the `pgvector/pgvector:pg16` image); database-backed suites are skipped unless `TEST_DATABASE_URL` is set.
- Other existing documentation still overstates parts of the running stack; this README reflects the inspected Compose configuration.
- The full Compose stack cannot currently start: the services read `docker/.env`, which does not exist, and `scripts/dev.ps1` creates only the root `.env` (see Quick Start). Helper scripts also reference services that no longer exist (`worker`, `frontend`, `ollama-init`) and Prometheus/Grafana/Flower endpoints that nothing serves.
- Production readiness is not established: no TLS, secrets management, scaling, or hardened deployment docs.

---

## Quick Start

### Prerequisites

- Docker Desktop or Docker Engine + Compose v2
- Node.js 20+ for frontend development
- Python 3.12 for backend dev/test
- 8 GB+ RAM recommended for model support

### 1. Prepare environment

```powershell
cd <repository-root>
copy .env.example .env
```

`CORS_ORIGINS` is the browser-origin allowlist used by both HTTP CORS
middleware and WebSocket Origin validation. It must be a JSON array of exact
origins, including the scheme and port where applicable; do not use `*` or
comma-separated values. The example in the root `.env.example` is commented
out so local development keeps the configured localhost defaults.

Where environment files are read:

- Backend run directly on the host: the settings loader searches parent
  directories for `.env`, so the repository-root `.env` (created from
  `.env.example` above, and by `scripts/dev.ps1`) or the process environment
  is used.
- Compose stack (`docker/docker-compose.yml`): `api`, `worker-ingest`,
  `worker-processing`, `worker-enrichment`, and `celery-beat` declare
  `env_file: .env`. Compose resolves that path relative to the project
  directory (the directory of the first `-f` Compose file), i.e.
  `docker/.env`. These five services receive variables from that file.
  `postgres`, `redis`, `ollama`, `nginx`, and `opensearch` do not declare
  `env_file`, so they do not receive its variables as container environment
  entries. Compose interpolation also reads `docker/.env` for `${VAR}`
  substitutions in the Compose model; this does not automatically inject
  those variables into every service. Neither mechanism reads the
  repository-root `.env`.

**Known blocker (verified):** `docker/.env` is required by the Compose stack
but does not exist in the repository, and no script creates it.
`docker compose -f docker/docker-compose.yml config` currently fails with
`env file .../docker/.env not found`. Creating and populating `docker/.env`,
and repairing the helper scripts, is a pending infrastructure task; until it
is resolved, a full-stack startup cannot be documented as working. Keeping
root `.env` and `docker/.env` in sync manually would be drift-prone, and
unifying them is a separate pending decision; the two-file setup must not be
treated as a permanent architecture.

### 2. Start the stack

No verified-working full-stack startup command is documented here (see the
known blocker above). The stack is defined in `docker/docker-compose.yml`;
frontend development can run independently (step 4). To run the backend
directly on the host against PostgreSQL published on `127.0.0.1:5432`, set
`POSTGRES_HOST=localhost` in the repository-root `.env`. The `.env.example`
default `postgres` resolves only inside the Docker Compose network.

### 3. Verify the stack

`scripts\verify.ps1` exists but currently checks Prometheus/Grafana/Flower
endpoints and a `worker` service that no Compose file defines, so those
checks fail by design. While the API is running, the health probes can be
checked directly (`GET /api/v1/health` and `GET /api/v1/ready`).

### 4. Run frontend locally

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

---

## GitHub CI

CI is configured in `.github/workflows/ci.yml` with the following jobs:

- `frontend`: install dependencies, lint, typecheck (`npx tsc --noEmit`), run tests, and build.
- `backend`: install Python dependencies and run `pytest` against ephemeral
  `pgvector/pgvector:pg16` and Redis service containers, plus worker DB-session
  suites, an Alembic-migration step, enrichment recovery/migration/parity
  suites, and an informational real-broker integration step marked
  `continue-on-error: true` — a green run does not validate that step.

This is a strong starting point; keep the workflow updated if the package manager or test commands change.

---

## Recommended Improvements

1. Repair the Compose environment setup (`docker/.env` is required but missing) and decide whether to unify it with the repository-root `.env`.
2. Repair the stale helper scripts (`scripts/dev.ps1`, `scripts/verify.ps1`, `scripts/rebuild-*.ps1`, `Makefile`), which reference services that no longer exist.
3. Add production deployment and secrets guidance.
4. Consolidate backend dependency management between `pyproject.toml` and `requirements.txt`.
5. Clean the git working tree before pushing or tagging releases.
6. Remove or regenerate the stale OpenAPI snapshots (`openapi.json`, `docker/openapi.json`, `docker/api.json`); contributor docs and issue templates already exist.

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
