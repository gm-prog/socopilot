"""Add missing indexes for model/migration parity

Revision ID: a9c3f27e51d4
Revises: e9588ba7264a
Create Date: 2026-11-04

Forward-only migration. Revision e9588ba7264a ("refactor_models_to_use_
tenant_mixin") changed ORM metadata only, so models declared indexes that
no migration ever created. This migration creates those indexes for both
fresh and existing databases:

- ix_alert_embeddings_tenant_id   (alert_embeddings.tenant_id)
- ix_alert_iocs_tenant_id         (alert_iocs.tenant_id)
- ix_enrichment_jobs_tenant_id    (enrichment_jobs.tenant_id)
- ix_enrichment_results_tenant_id (enrichment_results.tenant_id)
- ix_enrichment_results_alert_id  (enrichment_results.alert_id)
- ix_enrichment_results_job_id    (enrichment_results.job_id)
- ix_enrichment_results_provider  (enrichment_results.provider)
- ix_ingest_dlq_tenant_id         (ingest_dlq.tenant_id)
- ix_ingest_dlq_correlation_id    (ingest_dlq.correlation_id)

Safety for existing databases:
- Every CREATE INDEX is guarded with IF NOT EXISTS semantics, so databases
  where an operator already created an equivalent index are untouched and
  the migration becomes a no-op for that index.
- No constraint, index, column, or row from any earlier migration is
  dropped or altered.
- Plain CREATE INDEX takes a write lock on the target table while it runs.
  For very large tables an operator may pre-create an index CONCURRENTLY
  out-of-band; the guard below then simply skips it.

There is intentionally no downgrade: this migration is forward-only and
must never drop the indexes it creates.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "a9c3f27e51d4"
down_revision: Union[str, None] = "e9588ba7264a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MISSING_INDEXES = (
    ("ix_alert_embeddings_tenant_id", "alert_embeddings", "tenant_id"),
    ("ix_alert_iocs_tenant_id", "alert_iocs", "tenant_id"),
    ("ix_enrichment_jobs_tenant_id", "enrichment_jobs", "tenant_id"),
    ("ix_enrichment_results_tenant_id", "enrichment_results", "tenant_id"),
    ("ix_enrichment_results_alert_id", "enrichment_results", "alert_id"),
    ("ix_enrichment_results_job_id", "enrichment_results", "job_id"),
    ("ix_enrichment_results_provider", "enrichment_results", "provider"),
    ("ix_ingest_dlq_tenant_id", "ingest_dlq", "tenant_id"),
    ("ix_ingest_dlq_correlation_id", "ingest_dlq", "correlation_id"),
)


def upgrade() -> None:
    for index_name, table_name, column_name in MISSING_INDEXES:
        op.execute(
            f"""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_indexes WHERE indexname = '{index_name}'
                ) THEN
                    CREATE INDEX {index_name} ON {table_name} ({column_name});
                END IF;
            END $$;
            """
        )


def downgrade() -> None:
    raise NotImplementedError(
        "a9c3f27e51d4 is forward-only: it only adds indexes and must not "
        "drop them. Restore an earlier schema state from backups or a "
        "reviewed migration instead."
    )
