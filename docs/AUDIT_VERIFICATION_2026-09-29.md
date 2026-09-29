# Audit verification — 2026-09-29

An audit report was forwarded with five sections of findings about the backend.
Every claim below was checked against the code before anything was changed,
because one of the report's central recommendations would have broken alert
ingestion outright.

Verification method: read the live code paths, then install the declared
dependencies in a clean venv and run the suite (`142 passed`). Two of the
findings only became visible *because* the suite was actually executed.

---

## 1. Verdicts

| # | Report claim | Verdict | Evidence |
|---|---|---|---|
| 1 | `/ingest/alerts` → `IngestService.accept_alert` → `RawEvent` → `dispatch_ingest_pipeline` | **TRUE** | `api/v1/ingest.py:156`, `ingest/service.py:49` |
| 2 | `/ingest/event` → `IngestEventService.queue_event` → `process_ingest_event.delay` | **TRUE** | `ingest/event_service.py:106` |
| 3 | Dedup = fingerprint + time bucket, tenant scoped | **TRUE** | `dedup/engine.py:33-39` |
| 4 | Correlation scans a 5-minute window, emits brute force / port scan / credential stuffing | **TRUE** | `correlation/engine.py:43` (`window_minutes=5`) |
| 5 | IOC extraction returns `ips` / `domains` / `urls` / `hashes` | **TRUE** | `services/ioc_extractor.py:123` (the report's filename `ioc_extractor.py` is right; it lives under `app/services/`) |
| 6 | Queue map: ingest→`ingest`, health/phase2→`processing`, `phase2.index_alert_opensearch`→`enrichment`, enrichment→`enrichment` | **TRUE** | `workers/celery_app.py:30-39` |
| 7 | **"The legacy ingest chain in `ingest_chain.py` and `ingest_pipeline.py` is not used by the active API path"** | **FALSE — dangerous** | See §2 |
| 8 | No `beat_schedule` anywhere; `celery-beat` runs idle | **TRUE** | No `beat_schedule` / `on_after_finalize` / `add_periodic_task` in any `.py` |
| 9 | OpenSearch fallback returns `[]` rather than a real SQL search | **TRUE** | `elasticsearch/client.py` — `PostgreSQLSearchBackend.search_alerts` returned `[]` |
| 10 | Ollama failure → zero vector → pgvector query still runs → reported `SUCCESS` | **TRUE** | `api/v1/search.py` swallowed the exception and substituted `[0.0] * 768` |
| 11 | Pub/Sub: Celery → Redis `socopilot:alerts` → broker → WebSocket → Zustand | **TRUE** | `realtime/alerts.py:23`, broker started in `main.py:134`, `api/v1/websocket.py:17` |
| 12 | Redis result backend drifts between env (`/1`) and compose (`/0`) | **PARTLY** | Compose's `environment:` block wins over `env_file:`, so runtime is `/0` for both — not a live bug, but the template misdescribed the running config |
| 13 | Qdrant config is dead | **TRUE** | Only `config.py` + `.env.example` referenced it; no code, service, or dependency |
| 14 | "DB driver stack only partially declared" (`psycopg2-binary` vs `postgresql://`) | **TRUE — and it breaks startup** | See §3 |

### New findings the report missed

| # | Finding | Evidence |
|---|---|---|
| N1 | `accept_alert` never committed `celery_task_id` / `status="queued"` — it stopped at `flush()`, so both were discarded. Rows stayed at `received` with a NULL task id. | `ingest/service.py` (pre-fix), vs `event_service.py:120` which does commit |
| N2 | The autouse "no network calls" test fixture does not protect `from X import Y` bindings, so tests touching `search.py` reached the real httpx client. | `tests/conftest.py:86` patches `app.services.ollama_client.OllamaClient`; `search.py` imported the name directly |
| N3 | `scripts/dev.ps1`, `rebuild-backend.ps1`, `rebuild-phase2.ps1` reference a compose service named `worker`, which does not exist (services are `worker-ingest` / `-processing` / `-enrichment`). | grep in `scripts/` |
| N4 | The DLQ has no drain path: failures are recorded (`dlq/service.py`) but nothing replays them and no schedule exists. | no caller of `mark_replayed` / no replay task |

---

## 2. The claim that would have broken ingestion

The report recommended: *"Remove or explicitly mark legacy `ingest_chain` and
`ingest_pipeline` code if it is unused."*

`ingest_chain.py` is **live**. `dispatch_ingest_pipeline` is called by:

- `app/ingest/service.py:49` — the handler behind `POST /api/v1/ingest/alerts`
- `app/replay/service.py:31` — the replay endpoint

Deleting it breaks alert ingestion. Both modules now carry a docstring saying
so, so the next reader does not repeat the mistake.

`ingest_pipeline.py` is genuinely mixed, so it was **not** deleted:

- `parse_and_chunk_document_task` **is** live — it backs `POST /api/v1/ingest/document`
- `capture_raw_event`, `process_alert`, `enrich_alert` are not dispatched anywhere,
  but they are Celery-registered (task ids from an older deployment must still
  resolve) and `tests/test_ingest_pipeline.py` references `process_alert`.
  They are marked legacy in the module docstring; removing them is a deliberate
  migration, not an audit cleanup.

---

## 3. The startup-breaking one (only found by running the suite)

`database_url_sync` produced a bare `postgresql://...` URL. SQLAlchemy **2.1
changed the default**: a bare `postgresql://` now resolves to psycopg (v3), not
psycopg2. The project ships `psycopg2-binary`, so sync-engine construction died
with:

```
ModuleNotFoundError: No module named 'psycopg'
```

That broke app startup (`main._test_sync_database_connection`) and the Celery
workers, and 5 of the 29 test modules failed at *collection*. The fix pins the
URL to `postgresql+psycopg2://`, matching the driver actually declared. The same
bug existed as a hardcoded URL in `workers/tasks/ingest_pipeline.py`, which now
uses `settings.database_url_sync`.

Before the fix: `5 errors during collection`. After: `142 passed`.

---

## 4. Fixes applied

| Fix | File | Change |
|---|---|---|
| Sync DB driver pinned to psycopg2 | `core/config.py`, `workers/tasks/ingest_pipeline.py` | `database_url_sync` → `postgresql+psycopg2://`; legacy module uses settings instead of a hardcoded URL |
| Persist task id + status | `ingest/service.py` | Commit after dispatch (was flush-only); on broker failure mark the row `failed` and raise `RuntimeError` → HTTP 503, matching `/ingest/event` |
| Honest semantic-search failure | `api/v1/search.py` | Log and return `EMBEDDING_SERVICE_UNAVAILABLE` instead of querying with a zero vector and reporting `SUCCESS` |
| Real PostgreSQL search fallback | `integrations/elasticsearch/client.py` | Tenant-scoped ILIKE over `normalized_alerts`; refuses an unscoped query rather than leaking across tenants |
| Idle `celery-beat` removed | `docker/docker-compose.yml`, `scripts/rotate_secrets.py`, `docs/SECURITY_RUNBOOK.md` | Service removed with a note; references updated |
| Dead Qdrant config removed | `core/config.py`, `.env.example` | Settings and env vars deleted |
| Redis drift resolved | `.env.example` | Template now matches compose (`/0`) with a note explaining precedence |
| Live/legacy paths documented | `pipelines/ingest_chain.py`, `workers/tasks/ingest_pipeline.py` | Docstrings state exactly which entry points depend on them |
| Minor cleanups | `workers/tasks/__init__.py`, `api/v1/ingest.py` | Dropped a duplicate dead import; moved mid-file imports to the top |

Regression tests added (`backend/tests/`):

- `test_ingest_service_persistence.py` — asserts the task id/status are committed
  (await_count == 2), and that a broker failure marks the row `failed` instead of
  leaving it at `received`.
- `test_search_semantic_degraded.py` — asserts an embedding failure returns
  `EMBEDDING_SERVICE_UNAVAILABLE` and **does not** execute a vector query.

Both were checked against the pre-fix code: 4 of the 5 new tests fail on the old
code and all 5 pass on the new code, so they are real regression guards rather
than tests written to match current behaviour.

---

## 5. Deliberately not fixed

| Item | Why not |
|---|---|
| DLQ has no drain path (N4) | Fixing it means designing retry semantics, backoff and a max-attempts policy — new behaviour, not a defect fix. Needs a decision first. |
| Legacy tasks `capture_raw_event` / `process_alert` / `enrich_alert` | Deleting them breaks `tests/test_ingest_pipeline.py` and would orphan task ids from any in-flight deployment. Marked, not removed. |
| `scripts/*.ps1` reference a nonexistent `worker` service (N3) | They are already broken independently of this audit; fixing them is a separate pass. |
| OpenSearch "silent" `index_alert_sync` returning `None` on failure | Logging-and-continue is a reasonable choice for indexing; the operational gap is alerting on the warning, which is a monitoring task. |
| `docker-compose-fixed.yml` / `docker-compose.yml.bak` | Stale fragments (they reference the old `worker` service). Not the canonical file — `Makefile` uses `docker/docker-compose.yml`. |

## 6. Suggested follow-ups

1. Decide the DLQ story: add a scheduled drain (and reinstate `celery-beat`), or
   document that replay is manual via `/api/v1/replay`.
2. Extend the test safety net to patch `from`-imported names, or import modules
   lazily, so "no network calls" actually holds (N2).
3. Re-check `.env` vs `.env.example` locally — `docker/.env` is gitignored, so
   aligning the template does not update a live env file.
