"""add_alert_embeddings_embedding_v

Adds the additive pgvector storage of the alert embeddings.

The column is:

* **nullable** -- a row that has not been converted yet stays NULL and is
  invisible to a typed reader; the backfill fills it in.  The migration
  therefore does not rewrite the table and does not lock it for a long
  time.
* **dimension-unconstrained** (``VECTOR``, not ``VECTOR(768)``) -- the
  embedding dimension is configurable (``EMBEDDING_DIMENSIONS``) and an
  unknown model family may declare any positive dimension, so a fixed
  dimension would reject legitimate vectors of other profiles.
* **unindexed** -- no composite B-tree and no HNSW/IVFFlat index is
  created here.  pgvector cannot build an ANN index on a column without a
  fixed dimension, and the exact search is the only reader this stage
  prepares.

The existing JSONB ``vector`` column and the ``model_name`` semantics are
untouched: this migration only adds a column and is reversible by
dropping it.

Revision ID: d4e7b1a92c58
Revises: e7c2a91b4d30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4e7b1a92c58"
down_revision: str | None = "e7c2a91b4d30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The chain already creates the extension in c656387cf416; the IF NOT
    # EXISTS keeps this migration self-sufficient on a database where the
    # extension was installed out of band.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector;")
    op.add_column(
        "alert_embeddings",
        sa.Column("embedding_v", Vector(), nullable=True),
    )


def downgrade() -> None:
    # Only the derived typed representation is dropped.  The JSONB vector
    # and the model_name of every row survive, so the typed column can be
    # rebuilt by running the backfill again.
    op.drop_column("alert_embeddings", "embedding_v")
