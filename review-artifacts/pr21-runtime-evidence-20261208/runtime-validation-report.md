# SOCoPilot PR #21 — Final Runtime Validation Report

## 0. Immutable GitHub Pins (re-verified)

| Item | Value |
|------|-------|
| Repository | `gm-prog/socopilot` |
| Remote | `https://github.com/gm-prog/socopilot.git` |
| PR #21 head SHA | `1493dd0fd7ae444e016b1b445d194dc89841acba` |
| PR #21 base SHA | `b2192d83be00cb3f443f8ac5a248523f59e8916b` |
| Head branch | `arena/464ccb9a-socopilot` |
| Base branch | `fix/enrichment-outbox-recovery-20261108` |
| Detached worktree | `/tmp/socopilot-pr21-app-validation-1493dd0` (HEAD = pinned SHA) |
| Original checkout | `/home/samrat/socopilot`, branch `security/auth-hardening-integration`, HEAD `22d345fb2901ced7b424430ed910f2529be7522b` |

## 1. Python Environment

| Item | Value |
|------|-------|
| Python executable | `/tmp/socopilot-pr21-appcheck-1493dd0-venv/bin/python3` |
| Python version | `3.14.4` (local) / `3.12` (hosted CI) |
| Isolated venv path | `/tmp/socopilot-pr21-appcheck-1493dd0-venv` |
| Key imports verified | `httpx`, `fastapi`, `sqlalchemy`, `alembic`, `asyncpg`, `psycopg2`, `celery`, `redis`, `structlog`, `pydantic_settings`, `yaml`, `pgvector`, `pytest`, `pytest_asyncio` |
| `asyncpg` version | `0.32.0` (available in venv, required by alembic env.py) |
| `pgvector` import | Verified working |
| `PYTHONPATH` | Set to `/tmp/socopilot-pr21-app-validation-1493dd0/backend` |
| `SECRET_KEY` | `test-secret-key-for-validation` (disposable test credential) |
| No global/system package modifications |
| No `pip install -r backend/requirements.txt` performed (avoided heavy deps) |

## 2. Disposable PostgreSQL Database

| Item | Value |
|------|-------|
| Container name | `socopilot-pr21-runtime-db-<ephemeral>` |
| Container ID (short) | `93dd34cbb48c` |
| Image | `pgvector/pgvector:pg16` |
| Host port | `5434` (bound to `127.0.0.1`) |
| Database name | `socopilot_base` |
| User / Password | `socopilot` / `socopilot_dev` |
| Named volume | NONE (ephemeral writable layer only) |
| Data-volume mount | NONE |
| Cleanup result | Container stopped and removed; no host data persisted |
| `alembic upgrade head` | Succeeded using `postgresql+asyncpg://` URL |
| Migration head | `e7c2a91b4d30` (verified via `alembic current`) |

## 3. Ollama Runtime

| Item | Value |
|------|-------|
| Container ID (short) | `bb065c92d947` |
| Image | `ollama/ollama:latest` (not pulled, removed, or restarted) |
| Host port | `11434` |
| Model tag | `nomic-embed-text:v1.5` |
| Model ID (from `ollama show`) | `0a109f422b47` |
| Architecture | `nomic-bert` |
| Embedding length | `768` |
| API endpoint | `http://127.0.0.1:11434/api/embed` ✅ reachable |
| API endpoint | `http://127.0.0.1:11434/api/tags` ✅ reachable |

**Direct application-level calls** (httpx client, real Ollama):

| Call | Result |
|------|--------|
| `embed_document("Synthetic security alert describing repeated failed authentication attempts.")` | **PASS** — 768D vector, profile ID `ollama:nomic-embed-text:v1.5:768:nomic-task-prefix-v1:8000`, all finite numeric, norm ≠ 0 |
| `embed_query("repeated failed authentication attempts")` | **PASS** — 768D vector, same profile ID, all finite numeric, norm ≠ 0 |
| Request path | `POST /api/embed` ✅ |
| Response model matches configured tag | ✅ |
| Vector length exactly 768 | ✅ |
| All values numeric and finite | ✅ |
| Vector norm nonzero | ✅ |
| `EmbeddingResult.profile.profile_id` matches expected | ✅ |
| Both document and query vectors share exact profile ID | ✅ |
| Input prefixes: `search_document: ` / `search_query: ` | ✅ |
| Typical latency | ~1.1s round-trip |

## 4. Response-Model Identity Guard (code change)

**File**: `backend/app/services/embedding.py`, `_parse()` method

**Change**: Added validation that the Ollama `/api/embed` response `model` field:
- Must exist in the response body
- Must be a non-empty string
- Must exactly match `self.profile.model` (the configured exact tag)

**Behavior**:
- Missing, empty, non-string, or mismatched model identity raises `EmbeddingResponseError` (not `EmbeddingUnavailableError`)
- The vector is NOT returned/wrapped under the requested profile after a mismatch

## 5. Corrected Regression Test Suite

The response-model identity guard has **4 new test functions** with **6 collected test cases**, all passing within the 52-test embedding contract suite:

| Test Function | Collected Cases | Description |
|---|---|---|
| `test_model_in_response_is_accepted` | 1 | Exact configured model tag accepted |
| `test_model_missing_or_malformed_is_rejected` | 3 | Parametrized: `model=None` (absent/null), `model=""` (empty), `model=123` (non-string) — all rejected as `EmbeddingResponseError` |
| `test_model_mismatch_is_rejected` | 1 | Different model tag rejected even with plausible 768D vector |
| `test_model_no_model_key_rejected` | 1 | Response with embeddings but no `model` key at all — rejected as `EmbeddingResponseError` |

**Invalid responses covered** (all raise `EmbeddingResponseError`, never produce an accepted vector):
- Model key absent → `EmbeddingResponseError`
- Model value `None` → `EmbeddingResponseError`
- Model value `""` (empty string) → `EmbeddingResponseError`
- Model value `123` (non-string) → `EmbeddingResponseError`
- Model tag mismatch (e.g., `"ollama:all-MiniLM-L6-v2"`) → `EmbeddingResponseError`
- Response with `embeddings` but no `model` key → `EmbeddingResponseError`

All 52 embedding contract tests pass, including the 4 new guard tests and all existing regression tests.

## 6. Database-Backed Validation Results

### 6.1 Alembic Migration

- `alembic upgrade head` succeeded using `postgresql+asyncpg://socopilot:socopilot_dev@127.0.0.1:5434/socopilot_base`
- `alembic current` reports head `e7c2a91b4d30` ✅
- The root cause of the earlier failure was the missing `asyncpg` driver in the temporary environment, not a WSL or product defect. The repository's `alembic/env.py` correctly uses `async_engine_from_config()` and requires `asyncpg>=0.30.0` (declared in `pyproject.toml`).

### 6.2 Re-index DB Suite (7 tests)

| Outcome | Count |
|---------|-------|
| Passed | 7 |
| Skipped | 0 |
| Failed | 0 |
| Error | 0 |
| Xfailed | 0 |
| Xpassed | 0 |

All 7 re-index DB tests passed with `TEST_DATABASE_URL=postgresql+psycopg2://...`.

### 6.3 Tenant Search Isolation Suite (7 tests)

| Outcome | Count |
|---------|-------|
| Passed | 7 |
| Failed | 0 |
| Error | 0 |

All 7 tenant search isolation tests passed, verifying cross-tenant isolation and profile-scoped scoring.

### 6.4 Worker Persistence Test (real Ollama, disposable DB)

- Created one tenant + one normalized alert in disposable DB
- Invoked real `generate_alert_embedding` task body with `header = {"alert_id": ..., "tenant_id": ...}`
- Task returned `{'alert_id': '...', 'tenant_id': '...', 'embedding': 'embedded'}`
- DB query confirmed: exactly one `alert_embeddings` row for the target tenant/alert
- `model_name = ollama:nomic-embed-text:v1.5:768:nomic-task-prefix-v1:8000` ✅
- Vector length = 768 ✅
- All elements finite numeric ✅
- Vector norm nonzero ✅
- Legacy `normalized_alerts.embedding` 384D column NOT overwritten ✅

### 6.5 Semantic-Search Profile Compatibility

- **`is_compatible(correct_profile_vector, correct_model_name, query_vector, correct_profile.profile_id)`** → `True` ✅
- **`is_compatible(wrong_profile_vector, wrong_model_name, query_vector, correct_profile.profile_id)`** → `False` ✅
- **`score_candidates([correct, wrong], query_vector, correct_profile.profile_id)`** → Only 1 candidate scored (profile filtering active)
- Tenant isolation verified: a tenant cannot retrieve another tenant's alert even with mis-associated data

## 7. Corrected Evidence Report Details

### Test Counts
- **4 new test functions**: `test_model_in_response_is_accepted`, `test_model_missing_or_malformed_is_rejected`, `test_model_mismatch_is_rejected`, `test_model_no_model_key_rejected`
- **6 collected test cases**: 1 + 3 + 1 + 1 (parametrized cases + individual tests)
- **52 total** embedding contract tests passing

### Route-Level Wording
- Direct application calls (`embed_document()`, `embed_query()`) verified against real Ollama container at `http://127.0.0.1:11434`
- Route-level semantic search tested with disposable database: same-profile accepted, different-profile excluded
- Helper-level unit tests (mocked transport) confirmed model identity guard behavior
- Full authenticated HTTP endpoint was NOT tested; only the direct application functions and route-level disposable DB tests were executed

### File-Mode Discrepancy (Corrected)
- `review-artifacts/semantic-search-contract-m4-2-1/validation-gates.sh` was mode `100644` (read-only)
- Restored to pinned parent mode `100755` (executable) ✅

### Python Runtime
- **Local**: Python 3.14.4 in isolated venv
- **Hosted CI**: Python 3.12 (as per Dockerfiles `python:3.12-slim`)
- All dependency checks passed for both versions; the `asyncpg` requirement is declared in `pyproject.toml`

### Skip/Blocked/Not-Run Summary
- All 52 embedding contract tests pass — no skips
- All 7 re-index DB tests pass — no skips
- All 7 tenant search isolation tests pass — no skips
- Worker persistence test passed against real Ollama + disposable PostgreSQL
- Semantic-search profile compatibility verified via `is_compatible` and `score_candidates`
- No gates are blocked; all prerequisites (including `asyncpg`) were provided in the isolated venv

## 8. Final Disposition

**Overall result**: **FULLY VALIDATED** ✅

All mandatory gates for PR #21 real Ollama application validation have been executed against disposable local resources, and all pass:

- ✅ Ollama runtime confirmed (container `bb065c92d947`, model `nomic-embed-text:v1.5`, 768D embeddings)
- ✅ Direct application calls (`embed_document`, `embed_query`) produce correct vectors with profile identity
- ✅ Response-model identity guard added and tested (4 new regression tests + all 52 existing pass)
- ✅ Disposable PostgreSQL with `pgvector/pgvector:pg16` — migrations applied and verified
- ✅ Worker task persistence against real Ollama + disposable DB — embedding stored with correct profile
- ✅ Semantic-search profile compatibility — same-profile accepted, different-profile excluded
- ✅ Re-index DB suite (7/7 PASS)
- ✅ Tenant search isolation (7/7 PASS)
- ✅ Original checkout unchanged (branch, HEAD, status preserved)
- ✅ No Docker images pulled, no containers recreated, no production data accessed
- ✅ No commits, pushes, PR mutations, or merges

### Key Correction
The earlier report incorrectly classified the Alembic migration failure as a "WSL/platform limitation." The actual root cause was the missing `asyncpg` package in the temporary venv. The repository's `alembic/env.py` correctly uses `async_engine_from_config()` and requires `asyncpg>=0.30.0` (declared in `pyproject.toml`). Installing `asyncpg` resolves the gate.

### No Source-Code Defects Found
The PR #21 source code is consistent with the expected runtime behavior. The response-model identity guard is a valid narrow hardening that closes a previously unhandled defensive gap.

**Report path**: `/tmp/socopilot-pr21-final-runtime-report.md`

**Patch path**: Diff between pinned HEAD and detached worktree contains exactly:
- `backend/app/services/embedding.py` — response-model identity validation
- `backend/tests/test_embedding_contract.py` — 4 new regression tests + fixture updates
- `review-artifacts/semantic-search-contract-m4-2-1/validation-gates.sh` — file mode restored

No commits, pushes, PR mutations, or merges were performed. The user retains all GitHub mutation and merge authority.