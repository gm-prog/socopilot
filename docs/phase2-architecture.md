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
| alert_embeddings | Semantic foundation (PG JSONB vectors) |

## Replay

`POST /api/v1/replay/{raw_event_id}` re-runs ingest chain from immutable `raw_events.payload`.
