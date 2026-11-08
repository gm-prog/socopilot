# MANIFEST — Enrichment Idempotency Remediation (RECONSTRUCTED)

## Provenance (read this first)
- Base commit: `939c874b1a87837c486f057041133208a533fe89` (branch base, remote-verified on `hardening/reliability-tenant-search-20261106`)
- Branch: `fix/enrichment-idempotency-20261108` (recreated; the work was NEVER pushed or committed)
- **The original uncommitted working tree was destroyed by an Arena sandbox rebuild (#15) after delivery and before this review request.** Nothing was on the remote (per task rules: no commit/push authorization).
- This package is a **reconstruction** produced in the same session from:
  1. byte-exact replays of file contents preserved verbatim in the session transcript (complete write payloads plus every subsequent patch), and
  2. contract-faithful re-implementations where only fragments survived, guided by the recorded design contract and validated by re-running the full original verification battery.
- **Therefore: checksums identify THESE bytes, not the destroyed originals.** Files marked `[exact]` below are byte-faithful replays; `[hybrid]` mix exact and re-implemented sections; `[reimpl]` are re-implementations to the recorded contract.

## Changed files (13)
| File | Class |
|---|---|
| `backend/alembic/versions/b7e2d4a91c60_enrichment_idempotency_outbox.py` | [exact] (original write + all 3 follow-up patches replayed) |
| `backend/app/workers/tasks/phase2.py` | [exact] (rewrite heredoc + all 6 follow-up patches replayed) |
| `backend/app/workers/celery_app.py` | [exact] (beat-schedule block) |
| `backend/app/core/config.py` | [exact] (+5 settings block) |
| `backend/app/db/models/__init__.py` | [exact-equivalent] (import/export block) |
| `backend/tests/test_model_migration_parity.py` | [exact] (head pin + Tier-1 manifest test) |
| `backend/tests/test_e2e_ingest_pipeline.py` | [exact] (snapshot + equality blocks) |
| `backend/app/db/models/enrichment.py` | [hybrid] (additive spec re-applied; audit models byte-exact) |
| `backend/app/enrichment/dispatcher.py` | [hybrid] (lines 1–120 exact; get-or-create tail re-implemented) |
| `backend/app/workers/tasks/enrichment.py` | [hybrid] (claim/finalize/retry/impl sections exact; header/claim/merge re-implemented) |
| `backend/tests/test_enrichment_idempotency.py` | [reimpl] (13 tests, recorded names/bodies; 2 semantics corrections during re-verify) |
| `backend/tests/test_enrichment_execution.py` | [reimpl] (7 tests; fencing test verbatim) |
| `backend/tests/test_enrichment_migration.py` | [hybrid] (harness verbatim; seeds re-completed, 2 schema fixes) |

## Contents
- `enrichment-idempotency-939c874.patch` — `git diff HEAD` over a temporary index (includes new files); verified with `git apply --check` against a pristine `939c874b` checkout (rc 0).
- `enrichment-idempotency-implementation-939c874.tar.gz` — the 13 files, repo-relative paths.
- `SHA256SUMS` — checksums of all 13 files plus both artifacts.
- `MANIFEST.md` — this file.

## Re-verification matrix (all fresh runs, disposable PG 16.2 + pgvector, UTF8 DB)
| Check | Result |
|---|---|
| CI-mode full suite (`tests/`, no DB envs) | 203 passed, 45 skipped, rc 0 |
| Full DB-mode suite, 2 runs | 240 passed / 3 failed / 5 skipped (both runs) |
| The 3 DB-mode failures | `test_tenant_search_isolation.py` ×3 — reproduced failing at pristine `939c874b` on its own fresh DB (pre-existing) |
| Enrichment batteries (idempotency 13 + execution 7 + migration 4) | 24/24 passed |
| `alembic upgrade head` (fresh DB) | rc 0, head `b7e2d4a91c60` |
| `alembic check` (migrated DB) | "No new upgrade operations detected." rc 0 |
| Migration up/down/dedup/re-upgrade (real alembic, throwaway DBs) | 4/4 passed |
| `compileall` | OK |
| ruff per-file parity vs HEAD | all 9 modified files == HEAD counts; new files clean after fixes |

## Known defects found during review (left unfixed — review-only after reconstruction)
See the accompanying review (chat). Headline: (1) sweep's exhaust UPDATE ignores active publish leases (`publishing_until`) — a row being published at the attempt ceiling can be mislabeled `exhausted`; (2) no operator procedure or automated path resets `exhausted` rows, and duplicate dispatch never recreates a row for a job that already has one (by design) → exhausted work needs manual SQL to recover; (3) migration does not backfill outbox rows for pre-existing pending jobs whose broker tasks were lost pre-migration.
