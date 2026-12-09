# Phase 2 Architecture

## Pipeline (decoupled)

```
INGEST (Phase 1)                    POST-INGEST (Phase 2, async)
─────────────────                   ─────────────────────────────
Webhook → RawEvent                  dispatch_enrichment_jobs
  → normalize                       ↓ (per provider, enrichment queue)
  → extract_iocs (in memory)        AbuseIPDB / stubs → enrichment_results
  → severity / detection
  → dedup → persist NormalizedAlert + AlertIOC
  → correlation → commit

Parallel (non-blocking):
  • index_alert_opensearch
  • generate_alert_embedding → alert_embeddings
```

IOC extraction is performed in memory during the core ingestion task before
the persistence session is opened. On the normal persistence path,
`persist_v2_pipeline_result()` writes the `NormalizedAlert` and associated
`AlertIOC` rows through the same SQLAlchemy session; the caller commits the
session after correlation. This is core ingestion, not post-ingest
enrichment. See `backend/app/workers/tasks/ingest.py` (normalization,
extraction, session lifecycle and commit) and
`backend/app/services/v2_persist.py` (alert and IOC persistence).

## Storage

| Layer | Role |
|-------|------|
| PostgreSQL | System of record (alerts, IOCs, enrichment, DLQ) |
| OpenSearch | Optional search index (graceful fallback) |
| alert_embeddings | Semantic foundation: the JSONB `vector` column is the **canonical** stored representation; the nullable typed `embedding_v` column (pgvector) is a **second representation of the same numbers**, written in the same statement as the JSONB one |

## Semantic search

`alert_embeddings` stores every embedding twice: the JSONB `vector` column
and the typed `embedding_v` column. The typed column is **additive** — it
was added by the migration `d4e7b1a92c58` without touching a single row,
and it is nullable, so a row that has not been converted yet is simply not
visible to a typed reader.

The retrieval path is decided per tenant by the readiness of the tenant
(`backend/app/vector/exact.py`, `backend/app/api/v1/search.py`):

| State of the tenant | Path |
|---|---|
| holds no embedding at all | `no_matches` |
| holds embeddings of another vector space | `index_not_ready` (HTTP 409) |
| holds a current-profile row without its typed vector | `legacy_jsonb` — the complete legacy path serves the result |
| fully converted | `sql_exact` — PostgreSQL ranks the tenant's typed vectors |

A tenant is never served by a mixture of the two paths.

The conversion of the existing rows is an **operator step**, not a
migration and not an API request:
`backend/scripts/backfill_typed_vectors.py`, described in
[typed-vector-backfill-runbook.md](typed-vector-backfill-runbook.md). It
converts the numbers that are already stored — it never calls an embedding
provider and never re-embeds. It reports the readiness of the tenant by
reading the **same** aggregate and applying the **same** decision function
as the retrieval path above, so the operator's console and the search route
cannot disagree; a mutating run (`--apply`) requires an explicit `--report`
path, which is the per-batch checkpoint of the run and the hand-over to
`--resume-from`.

## Replay

`POST /api/v1/replay/{raw_event_id}` re-runs ingest chain from immutable `raw_events.payload`.
