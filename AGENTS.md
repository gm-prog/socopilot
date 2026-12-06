# AGENTS.md — AI Agent Instructions and Guardrails

Authoritative repository-level instructions for AI coding agents working in the
`gm-prog/socopilot` repository. `.github/copilot-instructions.md` points here and
adds only tool-specific notes. If any document disagrees with this file, raise
the contradiction instead of silently picking whichever is convenient. Source
code, configuration files and migrations always take precedence over prose.

Architecture facts in section A were verified against the repository at commit
`22d345fb2901ced7b424430ed910f2529be7522b` (tree
`6c8628e42a9da929aa0225f61398654f90adc3c6`). Re-verify before relying on them
if the base has moved.

## A. Project identity and architecture

SOCoPilot is an AI-assisted security-operations (SOC) alert triage platform.

- `backend/` - FastAPI application (`app/main.py`) with versioned routers under
  `app/api/v1/` (alerts, auth, cases, copilot, enrichment, health, ingest,
  investigation, iocs, replay, search, system, websocket) and a WebSocket alert
  stream (`app/api/ws/alerts.py`, publisher in `app/realtime/alerts.py`).
- Data layer: SQLAlchemy 2.x async models in `app/db/models/`. Tenant-scoped
  models inherit `TenantMixin` (`app/db/mixins.py`), which forces a non-null,
  indexed `tenant_id` foreign key to `tenants.id` with `ondelete=CASCADE`.
  Migrations live in `backend/alembic/`; the migration head at the verified
  base is `e7c2a91b4d30`.
- Workers: Celery (`app/workers/celery_app.py`) with a `default` queue and
  explicit task routing to the `ingest`, `processing` and `enrichment` queues
  (tasks under `app/workers/tasks/`). The full Compose stack runs dedicated
  services `worker-ingest`, `worker-processing`, `worker-enrichment` and
  `celery-beat`.
- Databases and services: PostgreSQL with the pgvector extension
  (`pgvector/pgvector:pg16` in CI and the full Compose stack; normalized alerts
  carry a vector embedding column with an HNSW index). Redis backs the Celery
  broker and result backend. Ollama provides local LLM and embedding models
  (`mistral:7b-instruct`, `nomic-embed-text:v1.5`, configured via
  `OLLAMA_HOST`; the embedding model tag is pinned exactly and is part of
  the vector-space identity — see `backend/app/services/embedding.py`).
  OpenSearch and Elasticsearch integrations exist but are feature-flagged off
  by default (`OPENSEARCH_ENABLED`, `ELASTICSEARCH_ENABLED` in
  `backend/app/core/config.py`).
- Enrichment: dispatcher (`app/enrichment/dispatcher.py`) over provider classes
  under `app/enrichment/providers/` and a durable dispatch outbox with
  idempotency, publisher fencing, backfill, redrive auditing and
  stale-delivery recovery guaranteed by migrations `b7e2d4a91c60`,
  `c3e8b7d40a71` and `e7c2a91b4d30` and the suites
  `tests/test_enrichment_recovery.py` and `tests/test_enrichment_migration.py`.
  Provider implementation status differs: AbuseIPDB is an actual HTTP API
  client (`https://api.abuseipdb.com/api/v2/check`; it returns a `skipped`
  result when no API key is configured), while the GreyNoise, Shodan and
  VirusTotal provider classes are stubs that unconditionally return a
  `skipped` result, and `EnrichmentDispatcher.DEFAULT_PROVIDERS` contains only
  `("abuseipdb",)`. Do not present or treat the three stubs as live provider
  integrations.
- `frontend/` - React + TypeScript + Vite single-page application (npm package
  name `socopilot-frontend`), Zustand stores under `src/store/`, Vitest tests,
  ESLint, lockfile in `frontend/package-lock.json`.
- Infrastructure: Docker Compose at `docker-compose.yml` (minimal stack:
  services `redis`, `postgres`, `api`) and `docker/docker-compose.yml` (full
  stack: services `postgres`, `redis`, `ollama`, `api`, `worker-ingest`,
  `worker-processing`, `worker-enrichment`, `celery-beat`, `nginx`,
  `opensearch`). CI is `.github/workflows/ci.yml`.

Implemented versus not:

- Implemented and test-covered at the verified base: the ingest and
  normalization pipeline, alert queue and search APIs, enrichment dispatch with
  durable outbox recovery, Celery workers, authentication with refresh tokens,
  case management, WebSocket alert streaming, and the React console.
  Investigation events exist as a data model and migrations
  (`app/db/models/investigation_event.py`), but no timeline router is mounted
  in the active router (`app/api/v1/router.py`), no runtime investigation
  timeline flow is wired, and no dedicated investigation-event/timeline tests
  were identified in `backend/tests/`; treat the investigation timeline as
  absent until implemented.
- Optional, feature-flagged integrations: OpenSearch/Elasticsearch indexing and
  Ollama-backed AI features require their external services; core flows must
  not depend on their availability.
- Unmerged candidates: open pull requests #9, #10 and #11 and candidate patches
  on review artifact branches (for example
  `review/triage-workbench-patch-20261113`) are NOT part of the integration
  line until merged. Do not treat their contents as implemented behavior, and
  do not assume prose documentation describes them.
- Anything described in documentation but absent from code and migrations is
  planned work, not an implemented capability.

## B. Engineering constraints

- Preserve existing architectural patterns unless an explicit, recorded
  decision authorizes a change.
- Do not silently introduce dependencies or replace infrastructure. New runtime
  dependencies belong in `backend/requirements.txt` or `frontend/package.json`
  with justification.
- Inspect the SQLAlchemy models in `backend/app/db/models/` and the Alembic
  migrations in `backend/alembic/versions/` before modifying the database.
- Keep API schemas (`backend/app/schemas/`), backend responses and frontend
  types (`frontend/src/`) consistent; do not let them drift apart.
- Preserve existing retry, idempotency, outbox and worker-recovery guarantees
  (see the enrichment outbox suites). Do not weaken or bypass them to make a
  change easier.
- Maintain tenant isolation in every data-access path; every tenant-scoped
  query must filter on tenant identity, including raw-event and search paths.
- Derive tenant identity from authenticated server-side context (the verified
  session or access token), never from untrusted request input such as body
  fields, query parameters or headers supplied by the client.
- Treat alert payloads, IOC values and external enrichment responses as
  untrusted input; validate and normalize before persistence or display.
- Treat AI-generated results (Ollama or any model backend) as suggestions, not
  as authoritative security decisions; analysts remain the decision-makers.

## C. Security requirements

- Never commit credentials, tokens or real secret values. The repository source
  (as of the verified base commit) contains two categories of credential-like
  strings, both strictly local/test-only: local-development database credential
  defaults in `backend/app/core/config.py` (PostgreSQL user/password/database
  field defaults) and in the Compose files `docker-compose.yml` and
  `docker/docker-compose.yml` (literal `POSTGRES_PASSWORD` values and
  `DATABASE_URL` entries with embedded credentials), plus job-scoped disposable
  CI credentials inside `.github/workflows/ci.yml`. Treat both categories as
  local/test-only: never reuse them in production, and never copy credential
  values into documentation, logs, examples or new code. Real configuration
  stays environment-driven.
- Never weaken authentication, authorization or tenant-isolation tests to make
  a change pass. If a security test fails, fix the cause.
- Preserve security failure behaviour and explicit error handling: deny by
  default, fail closed, and keep errors explicit rather than swallowed.
- Do not expose raw event payloads or sensitive tenant data unnecessarily, in
  API responses, logs, metrics or documentation examples.
- Use dedicated disposable databases for destructive tests; never run
  destructive statements against a shared or persistent database.
- Do not claim production readiness without evidence from executed verification.

## D. Git and repository safety

- Never modify `main` without explicit authorization.
- Never modify or merge open pull requests #9, #10 or #11 without explicit
  authorization.
- Never merge a pull request and never create one automatically; a human opens
  and merges pull requests.
- Work on a separate task branch named for the task; commit and push only to
  that branch.
- Verify the base commit SHA of your branch live (for example via the GitHub
  API) before implementing; do not trust stale branch information.
- Do not overwrite unrelated changes; re-check the remote state if anything
  looks like it moved.
- Keep every patch limited to the files the task authorizes. If a fix seems to
  require touching other files, stop and report instead of expanding scope.
- When finished, report the exact commit SHA, the changed-file list and a diff
  summary.

## E. Testing and verification

Use the commands supported by the current repository configuration.

Frontend gates (run from `frontend/`, matching the CI frontend job):

- `npm ci`
- `npm run lint`
- `npx tsc --noEmit -p tsconfig.json`
- `npm run test`
- `npm run build`

Backend (run from `backend/`):

- `pip install -r requirements.txt`
- `pytest -q`

Notes:

- Pytest settings live in `backend/pyproject.toml` (`asyncio_mode = auto`,
  testpaths `tests` and `guard_tests`) and in the root `pytest.ini` for the top-level `tests/`
  directory. Dev tooling (pytest, pytest-asyncio, httpx, ruff) is declared in
  the `dev` optional-dependencies of `backend/pyproject.toml`.
- Database-backed tests must use a dedicated disposable PostgreSQL database
  with the required configuration (`APP_ENV=test`, a throwaway `SECRET_KEY`,
  and `TEST_DATABASE_URL`/`DATABASE_URL` pointing at the disposable cluster),
  the same pattern the CI backend job uses with its ephemeral
  `pgvector/pgvector:pg16` service container. Schema-dependent suites need
  `python -m alembic upgrade head` first.
- CI (`.github/workflows/ci.yml`) runs the full backend test suite
  (`cd backend && pytest -q`, resolving both `tests/` and `guard_tests/` via `testpaths = ["tests", "guard_tests"]` in
  `backend/pyproject.toml`) plus additional targeted worker DB and enrichment
  recovery/migration suites against ephemeral service containers. The real
  Redis/broker integration step is informational and marked
  `continue-on-error: true`: a green CI run does not validate that step, the
  production runtime, or every possible integration path (external enrichment
  providers, Compose services, live ingestion).
- Do not claim a test passed unless it was actually executed. Clearly
  distinguish: local test results you ran, GitHub Actions results, static
  inspection, and unverified runtime behaviour. Runtime claims that require
  Docker Compose, Celery workers, live ingestion or external services must be
  backed by an actual run or explicitly marked unverified.

## F. Documentation discipline

- Source code and migrations take precedence over stale documentation.
- Identify contradictory documents and report them rather than silently
  choosing whichever is convenient.
- Distinguish implemented, partially implemented, stubbed, planned and
  unmerged functionality in all writing about the system.
- Significant architectural changes require an Architecture Decision Record
  (ADR) before or alongside the change; do not encode architectural drift into
  documentation silently.
- Do not invent endpoints, commands, service names, environment variables or
  test results. Every name you write must be verifiable in the repository
  (code, compose files, workflow files, package manifests).
