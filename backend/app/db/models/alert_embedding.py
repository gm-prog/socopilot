"""Alert semantic embeddings (Phase 2 foundation)."""

import uuid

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
