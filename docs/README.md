# SOCoPilot Documentation Index

This index classifies every tracked documentation file and artifact. It links
to them; it does not duplicate their contents.

Source code, database migrations, and actual configuration (Compose files,
CI workflows, package manifests) take precedence over any prose document.

## Provenance

- `AGENTS.md` was introduced on branch `docs/agent-guardrails-hardening-20261115`
  (commit `ab9553d`, independent-review corrections in `0526b43`).
- Its architecture facts were verified against the application baseline commit
  `22d345fb2901ced7b424430ed910f2529be7522b`
  (tree `6c8628e42a9da929aa0225f61398654f90adc3c6`). Re-verify against the
  current application baseline before relying on them if the baseline moves.

## Canonical

| Document | Status |
|---|---|
| [AGENTS.md](../AGENTS.md) | Canonical agent-process instructions (§A architecture facts verified against the baseline above; the one known factual contradiction is corrected in DOC-02a) |
| [.github/copilot-instructions.md](../.github/copilot-instructions.md) | Tool-specific companion pointing at AGENTS.md |

## Entry points

| Document | Status |
|---|---|
| [README.md](../README.md) | Project status and quickstart (corrected in DOC-02a; the full-stack quickstart is blocked by the missing `docker/.env`) |
| [openapi.json](../openapi.json) | OpenAPI snapshot artifact — stale and not valid UTF-8; regeneration is planned (API-01) |

## Architecture

| Document | Status |
|---|---|
| [architecture.md](architecture.md) | Pointers and claims corrected in DOC-02a; full rewrite planned (DOC-02b) |
| [phase2-architecture.md](phase2-architecture.md) | Current, with the pipeline-stage correction applied in DOC-02a and the semantic-search storage correction applied in Stage C (the `alert_embeddings` row no longer describes a JSONB-only storage) |
| [../backend/app/workers/PIPELINE_ARCHITECTURE.md](../backend/app/workers/PIPELINE_ARCHITECTURE.md) | Historical — documents the dormant legacy 3-stage chain; `capture_raw_event` is dispatched by no runtime path. Planned move to a history location (DOC-02b) |

## Frontend

| Document | Status |
|---|---|
| [../frontend/README.md](../frontend/README.md) | Needs correction — phase roadmap is stale (DOC-02f) |
| [../frontend/STORE_ARCHITECTURE.md](../frontend/STORE_ARCHITECTURE.md) | Needs correction — store names and migration notes are outdated (DOC-02f) |

## Process

| Document | Status |
|---|---|
| [../.github/CONTRIBUTING.md](../.github/CONTRIBUTING.md) | Partially stale — commands and branch names need correction |
| [../.github/pull_request_template.md](../.github/pull_request_template.md) | Partially stale — same command issues as CONTRIBUTING |
| [../.github/ISSUE_TEMPLATE/bug_report.md](../.github/ISSUE_TEMPLATE/bug_report.md) | Current (generic) |
| [../.github/ISSUE_TEMPLATE/feature_request.md](../.github/ISSUE_TEMPLATE/feature_request.md) | Current (generic) |
| [../backend/app/workers/tasks/INGEST_RULES.md](../backend/app/workers/tasks/INGEST_RULES.md) | Aspirational — currently not matched by `POST /api/v1/ingest/document`; policy decision pending |
| [../backend/app/workers/tasks/INGEST_GUARDRAILS.md](../backend/app/workers/tasks/INGEST_GUARDRAILS.md) | Empty file — retirement pending |

## Operations

| Document | Status |
|---|---|
| [typed-vector-backfill-runbook.md](typed-vector-backfill-runbook.md) | Current — the operator procedure for converting the stored JSONB embeddings of one tenant into the typed `alert_embeddings.embedding_v` column (`backend/scripts/backfill_typed_vectors.py`). Covers the dry run, the canary, the bounded apply, the resume, the full retry, the report (including the readiness the command reports and the completeness metadata a resume depends on), the locking and transaction discipline, the interruption and recovery model, and the design review. **No production, staging or persistent database has been converted by it**; it does not establish production readiness. |
| [../review-artifacts/semantic-search-contract-m4-2-1/REINDEX_RUNBOOK.md](../review-artifacts/semantic-search-contract-m4-2-1/REINDEX_RUNBOOK.md) | Current — the operator procedure for re-embedding the alerts of a tenant under a new embedding profile (`backend/scripts/reindex_embeddings.py`). A different job from the typed-vector backfill: it produces new embeddings instead of converting stored ones. |

## Historical evidence (retain; do not treat as current guidance)

| Document | Status |
|---|---|
| [../review-artifacts/enrichment-idempotency-939c874/MANIFEST.md](../review-artifacts/enrichment-idempotency-939c874/MANIFEST.md) | Reconstructed patch-set manifest; its base commit is an ancestor of the current line and the patch set is merged; superseded by later commits |
| [../docker/openapi.json](../docker/openapi.json) | Stale OpenAPI snapshot (deletion pending) |
| [../docker/api.json](../docker/api.json) | Stale OpenAPI snapshot (deletion pending) |

## Planned tasks (not existing documents)

- **API-01** — deterministic OpenAPI export script, regenerated `openapi.json`,
  and a CI freshness check (HTTP operations only; WebSocket routes are
  documented separately).
- **WS-DOC-01** — WebSocket alert-stream contract document (authentication,
  handshake, message schema, close codes, reconnect behavior).
- **DOC-02b** — canonical architecture and data-model documentation.

## Open decisions

- LICENSE file: none exists; licensing status is an open maintainer decision.
- `docker/.env`: required by the Compose stack, currently missing; provisioning
  and unification are pending infrastructure decisions (see the project README).
- Retirement of empty stubs (`INGEST_GUARDRAILS.md`, `soc.bat`,
  `run-soc-test.ps1`) and stale Compose variants.

## Discipline

Per `AGENTS.md` §F: report contradictions between documents rather than
silently choosing one; never invent endpoints, commands, service names,
environment variables, or test results; classify functionality as implemented,
partially implemented, stubbed, planned, or unmerged.
