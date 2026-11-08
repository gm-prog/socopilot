"""enrichment outbox recovery: publisher fencing, backfill, redrive audit

Revision ID: c3e8b7d40a71
Revises: b7e2d4a91c60
Create Date: 2026-11-08

Recovery-closing follow-up to b7e2d4a91c60:

- enrichment_dispatch_outbox.publish_claim_token: unique ownership token for
  publisher claims. Outcome writes (published / failure) must match the
  current token, so a stale publisher whose lease expired and was reclaimed
  can never clear or overwrite a newer publisher's claim.
- enrichment_outbox_redrive_log: audit trail for operator redrives of
  exhausted rows (who, when, reason, previous state/attempts).
- enrichment_outbox_backfill_map: records the rows created by this
  migration's backfill so the downgrade removes exactly those rows and
  nothing else.
- Backfill: every PRE-EXISTING pending enrichment job that has NO dispatch
  outbox row at all (i.e. it was created before the outbox existed and its
  original broker delivery can no longer be traced) receives one durable
  pending outbox row, making it eligible for normal reconciliation. The
  insert is guarded by NOT EXISTS (no rows for the job) and by the
  uq_enrichment_outbox_open_job partial unique index, so it cannot create
  duplicate open rows. Jobs that already have a row in ANY state (pending,
  published, exhausted) are deliberately left alone: their recovery or
  redrive follows the existing paths.

Downgrade removes exactly the backfilled rows (via the map), the audit
table, and the claim-token column. Forward-only at runtime: do NOT run
downgrade on deployed databases; it exists for reversible verification
environments.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c3e8b7d40a71"
down_revision: str | None = "b7e2d4a91c60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Publisher claim ownership token (fencing for publisher leases).
    op.add_column(
        "enrichment_dispatch_outbox",
        sa.Column("publish_claim_token", postgresql.UUID(as_uuid=True), nullable=True),
    )

    # 2. Redrive audit trail.
    op.create_table(
        "enrichment_outbox_redrive_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("outbox_row_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("requested_by", sa.String(length=255), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("previous_state", sa.String(length=32), nullable=False),
        sa.Column("previous_attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], ondelete="CASCADE",
            name="fk_enrichment_redrive_log_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["enrichment_jobs.id"], ondelete="CASCADE",
            name="fk_enrichment_redrive_log_job",
        ),
        sa.ForeignKeyConstraint(
            ["outbox_row_id"], ["enrichment_dispatch_outbox.id"], ondelete="CASCADE",
            name="fk_enrichment_redrive_log_outbox_row",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_enrichment_outbox_redrive_log_tenant_id",
        "enrichment_outbox_redrive_log",
        ["tenant_id"],
    )
    op.create_index(
        "ix_enrichment_outbox_redrive_log_job_id",
        "enrichment_outbox_redrive_log",
        ["job_id"],
    )

    # 3. Backfill map (audit of rows created below; consumed by downgrade).
    op.create_table(
        "enrichment_outbox_backfill_map",
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("outbox_row_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["enrichment_jobs.id"], ondelete="CASCADE",
            name="fk_enrichment_backfill_map_job",
        ),
        sa.ForeignKeyConstraint(
            ["outbox_row_id"], ["enrichment_dispatch_outbox.id"], ondelete="CASCADE",
            name="fk_enrichment_backfill_map_outbox_row",
        ),
        sa.PrimaryKeyConstraint("job_id"),
    )

    # 4. Backfill pre-existing pending jobs that have NO outbox row at all.
    #    Single statement: the CTE inserts one pending row per eligible job
    #    and records every created row in the map. NOT EXISTS excludes jobs
    #    that already have any outbox row; the partial unique index
    #    uq_enrichment_outbox_open_job is the final duplicate guard.
    op.execute(
        """
        WITH inserted AS (
            INSERT INTO enrichment_dispatch_outbox (
                id, tenant_id, job_id, state, attempts, created_at
            )
            SELECT gen_random_uuid(), j.tenant_id, j.id, 'pending', 0, now()
            FROM enrichment_jobs j
            WHERE j.status = 'pending'
              AND NOT EXISTS (
                  SELECT 1 FROM enrichment_dispatch_outbox o WHERE o.job_id = j.id
              )
            RETURNING id AS outbox_row_id, job_id
        )
        INSERT INTO enrichment_outbox_backfill_map (job_id, outbox_row_id)
        SELECT job_id, outbox_row_id FROM inserted
        """
    )


def downgrade() -> None:
    # Remove exactly the backfilled rows, then the map, then the audit
    # table, then the claim-token column.
    op.execute(
        """
        DELETE FROM enrichment_dispatch_outbox o
        USING enrichment_outbox_backfill_map m
        WHERE o.id = m.outbox_row_id
        """
    )
    op.drop_table("enrichment_outbox_backfill_map")
    op.drop_index("ix_enrichment_outbox_redrive_log_job_id", table_name="enrichment_outbox_redrive_log")
    op.drop_index("ix_enrichment_outbox_redrive_log_tenant_id", table_name="enrichment_outbox_redrive_log")
    op.drop_table("enrichment_outbox_redrive_log")
    op.drop_column("enrichment_dispatch_outbox", "publish_claim_token")
