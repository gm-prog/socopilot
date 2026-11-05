"""SQLAlchemy declarative base and mixins.

Tenant isolation is enforced with explicit per-query tenant_id predicates
(e.g. repositories and sensitive routes). The legacy global Query listener
that previously lived here was removed: it used SQLAlchemy APIs that do not
exist in 2.x (``filter_by_clause``) and ``Query.before_compile`` never fires
for 2.0-style ``select()`` statements, so it provided no enforcement.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.db.mixins import TenantMixin


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class UUIDPrimaryKeyMixin:
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )


# Import model modules so Alembic autogenerate sees the complete metadata.
from app.db import models  # noqa: E402,F401
