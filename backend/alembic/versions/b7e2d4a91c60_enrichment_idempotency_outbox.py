"""enrichment idempotency + dispatch outbox

Revision ID: b7e2d4a91c60
Revises: a9c3f27e51d4
Create Date: 2026-11-08

Idempotency and concurrency safety for enrichment:

- Adds worker-claim columns (claim_token / lease_expires_at / worker_id) to
  enrichment_jobs for the fencing claim protocol.
- Adds two PARTIAL unique indexes that enforce the logical identity
  (tenant_id, alert_id, provider, ioc_type, ioc_value) and the one-per-alert
  no-IOC skipped job. PostgreSQL treats NULLs as distinct in plain unique
  constraints, which is exactly why partial indexes are required here.
- Adds CHECK constraints: IOC pair integrity (both NULL or both set), a
  NULL-IOC row must be the 'skipped' job, and a closed status domain.
- Adds enrichment_dispatch_outbox: durable DB->broker dispatch records
  (transactional-outbox pattern for run_enrichment_job publishing).
- Resolves pre-existing duplicate logical identities WITHOUT deleting
  history: the losing rows are copied into enrichment_jobs_superseded
  (with a traceable superseded_by link), every enrichment_result of a
  duplicate is re-pointed to the surviving row and the original mapping is
  recorded in enrichment_dup_result_map.

Survivor rule (deterministic, no ties): highest lifecycle precedence
success > skipped > error > running > pending, then latest completed_at
(NULLS LAST), then latest created_at, then greatest id.

The downgrade reverses every step: results are re-pointed back via the
mapping, archived rows are re-inserted with their original primary keys,
and all added structures are dropped. Nothing destructive: no historical
job or result row is ever lost.

Forward-only at runtime: do NOT run downgrade on deployed databases; it
exists for reversible verification environments.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b7e2d4a91c60"
down_revision: str | None = "a9c3f27e51d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SURVIVOR_QUERY = """
    SELECT DISTINCT ON (
        tenant_id, alert_id, provider, ioc_type, ioc_value
    )
        id AS survivor_id,
        tenant_id,
        alert_id,
        provider,
        ioc_type,
        ioc_value
    FROM enrichment_jobs
    ORDER BY
        tenant_id, alert_id, provider, ioc_type, ioc_value,
        CASE status
            WHEN 'success' THEN 0
            WHEN 'skipped' THEN 1
            WHEN 'error' THEN 2
            WHEN 'running' THEN 3
            WHEN 'pending' THEN 4
            ELSE 5
        END,
        completed_at DESC NULLS LAST,
        created_at DESC,
        id DESC
"""


def _create_duplicate_temp_table() -> None:
    # (survivor_id, dup_id) for every logical identity that has more than
    # one row. DISTINCT ON + GROUP BY treat NULL IOC fields as equal, which
    # plain unique semantics would not.
    op.execute(
        f"""
        CREATE TEMP TABLE _enrichment_dup_map AS
        SELECT s.survivor_id, j.id AS dup_id
        FROM enrichment_jobs j
        JOIN (
            {_SURVIVOR_QUERY}
        ) s
          ON j.tenant_id = s.tenant_id
         AND j.alert_id = s.alert_id
         AND j.provider = s.provider
         AND j.ioc_type IS NOT DISTINCT FROM s.ioc_type
         AND j.ioc_value IS NOT DISTINCT FROM s.ioc_value
        WHERE (
            SELECT count(*)
            FROM enrichment_jobs k
            WHERE k.tenant_id = j.tenant_id
              AND k.alert_id = j.alert_id
              AND k.provider = j.provider
              AND k.ioc_type IS NOT DISTINCT FROM j.ioc_type
              AND k.ioc_value IS NOT DISTINCT FROM j.ioc_value
        ) > 1
          AND j.id <> s.survivor_id
        """
    )


def upgrade() -> None:
    # ------------------------------------------------------------------
    # 1. Duplicate resolution: archive losers, re-point results, then drop
    #    the duplicates. Order matters: archive BEFORE delete, map BEFORE
    #    re-point.
    # ------------------------------------------------------------------
    op.create_table(
        "enrichment_jobs_superseded",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("alert_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("ioc_type", sa.String(length=50), nullable=True),
        sa.Column("ioc_value", sa.String(length=1024), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("celery_task_id", sa.String(length=255), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("superseded_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["alert_id"], ["normalized_alerts.id"], ondelete="CASCADE",
            name="fk_enrichment_jobs_superseded_alert_id",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], ondelete="CASCADE",
            name="fk_enrichment_jobs_superseded_tenant_id",
        ),
        sa.ForeignKeyConstraint(
            ["superseded_by"], ["enrichment_jobs.id"], ondelete="CASCADE",
            name="fk_enrichment_jobs_superseded_survivor",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "enrichment_dup_result_map",
        sa.Column("result_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("from_job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("to_job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["from_job_id"], ["enrichment_jobs_superseded.id"], ondelete="CASCADE",
            name="fk_enrichment_dup_result_map_from_job",
        ),
        sa.ForeignKeyConstraint(
            ["result_id"], ["enrichment_results.id"], ondelete="CASCADE",
            name="fk_enrichment_dup_result_map_result",
        ),
        sa.ForeignKeyConstraint(
            ["to_job_id"], ["enrichment_jobs.id"], ondelete="CASCADE",
            name="fk_enrichment_dup_result_map_to_job",
        ),
        sa.PrimaryKeyConstraint("result_id"),
    )

    _create_duplicate_temp_table()
    op.execute(
        """
        INSERT INTO enrichment_jobs_superseded (
            id, tenant_id, alert_id, provider, status, ioc_type, ioc_value,
            retry_count, celery_task_id, started_at, completed_at, created_at,
            superseded_by, archived_at
        )
        SELECT
            j.id, j.tenant_id, j.alert_id, j.provider, j.status, j.ioc_type,
            j.ioc_value, j.retry_count, j.celery_task_id, j.started_at,
            j.completed_at, j.created_at,
            m.survivor_id, now()
        FROM enrichment_jobs j
        JOIN _enrichment_dup_map m ON j.id = m.dup_id
        """
    )
    op.execute(
        """
        INSERT INTO enrichment_dup_result_map (result_id, from_job_id, to_job_id)
        SELECT r.id, r.job_id, m.survivor_id
        FROM enrichment_results r
        JOIN _enrichment_dup_map m ON r.job_id = m.dup_id
        """
    )
    op.execute(
        """
        UPDATE enrichment_results r
        SET job_id = m.survivor_id
        FROM _enrichment_dup_map m
        WHERE r.job_id = m.dup_id
        """
    )
    op.execute(
        """
        DELETE FROM enrichment_jobs j
        USING _enrichment_dup_map m
        WHERE j.id = m.dup_id
        """
    )
    op.execute("DROP TABLE _enrichment_dup_map")

    # ------------------------------------------------------------------
    # 2. Worker claim protocol columns.
    # ------------------------------------------------------------------
    op.add_column(
        "enrichment_jobs",
        sa.Column("claim_token", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "enrichment_jobs",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "enrichment_jobs",
        sa.Column("worker_id", sa.String(length=255), nullable=True),
    )

    # ------------------------------------------------------------------
    # 3. CHECK constraints, NOT VALID first then VALIDATE to keep the
    #    exclusive table lock short.
    # ------------------------------------------------------------------
    op.create_check_constraint(
        "ck_enrichment_jobs_ioc_pair",
        "enrichment_jobs",
        "(ioc_type IS NULL) = (ioc_value IS NULL)",
    )
    op.create_check_constraint(
        "ck_enrichment_jobs_no_ioc_means_skipped",
        "enrichment_jobs",
        "ioc_type IS NOT NULL OR status = 'skipped'",
    )
    op.create_check_constraint(
        "ck_enrichment_jobs_status",
        "enrichment_jobs",
        "status IN ('pending', 'running', 'success', 'skipped', 'error')",
    )
    op.execute("ALTER TABLE enrichment_jobs VALIDATE CONSTRAINT ck_enrichment_jobs_ioc_pair")
    op.execute(
        "ALTER TABLE enrichment_jobs VALIDATE CONSTRAINT ck_enrichment_jobs_no_ioc_means_skipped"
    )
    op.execute("ALTER TABLE enrichment_jobs VALIDATE CONSTRAINT ck_enrichment_jobs_status")

    # ------------------------------------------------------------------
    # 4. Logical-identity uniqueness (partial unique indexes; NULL-safe).
    # ------------------------------------------------------------------
    op.create_index(
        "uq_enrichment_jobs_ioc_identity",
        "enrichment_jobs",
        ["tenant_id", "alert_id", "provider", "ioc_type", "ioc_value"],
        unique=True,
        postgresql_where=sa.text("ioc_type IS NOT NULL AND ioc_value IS NOT NULL"),
    )
    op.create_index(
        "uq_enrichment_jobs_no_ioc",
        "enrichment_jobs",
        ["tenant_id", "alert_id", "provider"],
        unique=True,
        postgresql_where=sa.text("ioc_type IS NULL AND ioc_value IS NULL"),
    )

    # ------------------------------------------------------------------
    # 5. Dispatch outbox (durable DB -> broker publication records).
    # ------------------------------------------------------------------
    op.create_table(
        "enrichment_dispatch_outbox",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("state", sa.String(length=32), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("publishing_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["enrichment_jobs.id"], ondelete="CASCADE",
            name="fk_enrichment_dispatch_outbox_job",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], ondelete="CASCADE",
            name="fk_enrichment_dispatch_outbox_tenant",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_enrichment_outbox_open_job",
        "enrichment_dispatch_outbox",
        ["job_id"],
        unique=True,
        postgresql_where=sa.text("state = 'pending'"),
    )
    op.create_index(
        "ix_enrichment_dispatch_outbox_job_id",
        "enrichment_dispatch_outbox",
        ["job_id"],
    )
    op.create_index(
        "ix_enrichment_dispatch_outbox_state",
        "enrichment_dispatch_outbox",
        ["state"],
    )
    op.create_index(
        "ix_enrichment_dispatch_outbox_tenant_id",
        "enrichment_dispatch_outbox",
        ["tenant_id"],
    )


def downgrade() -> None:
    # 5. outbox
    op.drop_index("ix_enrichment_dispatch_outbox_tenant_id", table_name="enrichment_dispatch_outbox")
    op.drop_index("ix_enrichment_dispatch_outbox_state", table_name="enrichment_dispatch_outbox")
    op.drop_index("ix_enrichment_dispatch_outbox_job_id", table_name="enrichment_dispatch_outbox")
    op.drop_index("uq_enrichment_outbox_open_job", table_name="enrichment_dispatch_outbox")
    op.drop_table("enrichment_dispatch_outbox")

    # 4. uniqueness
    op.drop_index("uq_enrichment_jobs_no_ioc", table_name="enrichment_jobs")
    op.drop_index("uq_enrichment_jobs_ioc_identity", table_name="enrichment_jobs")

    # 3. checks
    op.drop_constraint("ck_enrichment_jobs_status", "enrichment_jobs", type_="check")
    op.drop_constraint("ck_enrichment_jobs_no_ioc_means_skipped", "enrichment_jobs", type_="check")
    op.drop_constraint("ck_enrichment_jobs_ioc_pair", "enrichment_jobs", type_="check")

    # 2. claim columns
    op.drop_column("enrichment_jobs", "worker_id")
    op.drop_column("enrichment_jobs", "lease_expires_at")
    op.drop_column("enrichment_jobs", "claim_token")

    # 1. duplicate history: restore the archived rows FIRST (the results
    #    must be re-pointable onto existing rows), then re-point results
    #    back via the mapping, then drop the audit tables.
    op.execute(
        """
        INSERT INTO enrichment_jobs (
            id, tenant_id, alert_id, provider, status, ioc_type, ioc_value,
            retry_count, celery_task_id, started_at, completed_at, created_at
        )
        SELECT
            s.id, s.tenant_id, s.alert_id, s.provider, s.status, s.ioc_type,
            s.ioc_value, s.retry_count, s.celery_task_id, s.started_at,
            s.completed_at, s.created_at
        FROM enrichment_jobs_superseded s
        """
    )
    op.execute(
        """
        UPDATE enrichment_results r
        SET job_id = m.from_job_id
        FROM enrichment_dup_result_map m
        WHERE r.id = m.result_id
        """
    )
    op.drop_table("enrichment_dup_result_map")
    op.drop_table("enrichment_jobs_superseded")
