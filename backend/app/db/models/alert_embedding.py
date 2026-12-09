"""Alert semantic embeddings (Phase 2 foundation)."""

import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.mixins import TenantMixin


class AlertEmbedding(Base, UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin):
    __tablename__ = "alert_embeddings"

    # One embedding per alert: enforced by the database unique constraint
    # created by migration 003 (server-named alert_embeddings_alert_id_key).
    # Declared as a UniqueConstraint — NOT unique=True + index=True, which
    # would model a redundant second unique index that the database does
    # not have.
    __table_args__ = (
        UniqueConstraint("alert_id", name="alert_embeddings_alert_id_key"),
    )

    alert_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("normalized_alerts.id", ondelete="CASCADE"),
        nullable=False,
    )
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    vector: Mapped[list] = mapped_column(JSONB, nullable=False)
    text_source: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # The same embedding in the pgvector type (M4.2.2.2).
    #
    # This column is ADDITIVE: the JSONB `vector` above remains the
    # canonical stored representation and keeps its semantics unchanged.
    # The typed column is a second representation of the *same* numbers,
    # written in the same statement as the JSONB one, so that the two can
    # never disagree.
    #
    # The dimension is deliberately UNCONSTRAINED (`Vector()` without a
    # dimension), because the embedding dimension is configurable
    # (`EMBEDDING_DIMENSIONS`) and an unknown model family may declare any
    # positive dimension.  A fixed `vector(768)` column would reject the
    # vectors of a 384- or 1024-dimensional profile, which the profile
    # contract legitimately produces.
    #
    # The price of an unconstrained column is that it cannot carry a
    # pgvector ANN index (pgvector needs a fixed dimension to build one)
    # and that it accepts mixed dimensions.  Both are deliberate: no ANN
    # index is built in this stage, and every reader must compare the
    # dimension explicitly.  The column stays NULLABLE: a row that has not
    # been converted yet is simply not visible to a typed reader, and the
    # backfill fills it in.
    embedding_v: Mapped[list[float] | None] = mapped_column(
        Vector(),
        nullable=True,
    )
