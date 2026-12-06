"""Reusable audit-writing service for tenant-scoped workflow mutations.

Why this module exists
----------------------
``audit_log`` (model ``AuditLog``) has existed in the schema since the
original migration chain but nothing ever wrote to it: the analyst workflow
was a prototype, so every "who did what to this alert" question had no
durable answer. This service turns the existing table into the single,
reusable write path for workflow audit events.

Rules this module enforces
--------------------------
1. **No independent commit.** The service adds the row to the caller's
   session and flushes it. The audit row and the mutation it describes
   therefore share one transaction: if the audit insert fails, the whole
   transaction -- including the mutation -- is rolled back by
   ``app.db.session.get_db``. A successful mutation without its audit row
   is not representable.
2. **Server-derived identity.** ``tenant_id`` and ``actor_id`` are supplied
   by the caller from the authenticated request context. Nothing in this
   module reads them from client input.
3. **Safe metadata.** Metadata is bounded, JSON-serialisable and stripped of
   keys that could carry credentials, raw payloads or analyst note bodies.
   Analyst note *contents* and raw event payloads must never be passed in;
   the sanitiser drops such keys as a second line of defence rather than
   trusting every call site.
4. **One canonical resource type.** Normalized alerts are recorded as
   ``normalized_alert`` (see ``NORMALIZED_ALERT_RESOURCE``) so audit
   history can never be confused with the legacy ``alerts`` table.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models.audit import AuditLog

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------

#: Canonical resource type for normalized alerts (``normalized_alerts`` table).
NORMALIZED_ALERT_RESOURCE = "normalized_alert"

#: Resource-type aliases accepted by :func:`normalize_resource_type`. They all
#: resolve to the canonical normalized-alert resource type so that a caller
#: cannot accidentally split the audit history of one resource across several
#: resource types.
_RESOURCE_TYPE_ALIASES: dict[str, str] = {
    "alert": NORMALIZED_ALERT_RESOURCE,
    "alerts": NORMALIZED_ALERT_RESOURCE,
    "normalized_alert": NORMALIZED_ALERT_RESOURCE,
    "normalized-alert": NORMALIZED_ALERT_RESOURCE,
    "normalized_alerts": NORMALIZED_ALERT_RESOURCE,
}

# Audit actions emitted by the analyst alert workflow.
ACTION_LIFECYCLE_CHANGED = "alert.lifecycle_changed"
ACTION_ASSIGNED = "alert.assigned"
ACTION_REASSIGNED = "alert.reassigned"
ACTION_UNASSIGNED = "alert.unassigned"
ACTION_NOTES_CHANGED = "alert.notes_changed"
ACTION_TAGS_CHANGED = "alert.tags_changed"

# Bounds for audit metadata. Audit rows are read back by analysts, so a
# single event must never be able to grow without limit.
_MAX_METADATA_KEYS = 20
_MAX_METADATA_LIST_ITEMS = 20
_MAX_METADATA_VALUE_CHARS = 256
_MAX_METADATA_DEPTH = 3

#: Key fragments that must never appear in audit metadata. Dropping the whole
#: key is safer than truncating the value: a truncated secret is still a
#: secret.
_SENSITIVE_KEY_MARKERS: tuple[str, ...] = (
    "password",
    "passwd",
    "secret",
    "token",
    "credential",
    "api_key",
    "apikey",
    "authorization",
    "private_key",
    "hashed",
    "payload",
    "raw_event",
    "note",
    "notes",
)


def normalize_resource_type(resource_type: str) -> str:
    """Return the canonical resource type for ``resource_type``."""
    normalized = (resource_type or "").strip().lower()
    return _RESOURCE_TYPE_ALIASES.get(normalized, normalized[:100])


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in _SENSITIVE_KEY_MARKERS)


def _sanitize_value(value: Any, depth: int = 0) -> Any:
    """Convert ``value`` into a bounded, JSON-serialisable representation."""
    if value is None:
        return None
    if isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:_MAX_METADATA_VALUE_CHARS]
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (list, tuple, set)):
        items = list(value)[:_MAX_METADATA_LIST_ITEMS]
        return [_sanitize_value(item, depth + 1) for item in items]
    if isinstance(value, dict):
        if depth >= _MAX_METADATA_DEPTH:
            return "<truncated>"
        sanitized: dict[str, Any] = {}
        for raw_key, raw_value in list(value.items())[:_MAX_METADATA_KEYS]:
            key = str(raw_key)[:_MAX_METADATA_VALUE_CHARS]
            if _is_sensitive_key(key):
                logger.warning("audit_metadata_key_dropped", key=key)
                continue
            sanitized_value = _sanitize_value(raw_value, depth + 1)
            if sanitized_value is None:
                continue
            sanitized[key] = sanitized_value
        return sanitized
    return str(value)[:_MAX_METADATA_VALUE_CHARS]


def safe_audit_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Return a bounded, JSON-serialisable, secret-free copy of ``metadata``."""
    if not metadata:
        return {}
    sanitized = _sanitize_value(metadata)
    if not isinstance(sanitized, dict):  # pragma: no cover - defensive
        return {}
    # Fail closed on anything that would not survive a JSON round-trip.
    try:
        json.dumps(sanitized)
    except (TypeError, ValueError):  # pragma: no cover - defensive
        logger.warning("audit_metadata_not_serialisable")
        return {}
    return sanitized


async def record_audit_event(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID | None,
    action: str,
    resource_type: str,
    resource_id: UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    """Write one audit row inside the caller's transaction.

    The function never commits: the row is added and flushed so that a
    failure surfaces immediately and rolls the enclosing transaction back.
    """
    entry = AuditLog(
        tenant_id=tenant_id,
        actor_id=actor_id,
        action=action[:100],
        resource_type=normalize_resource_type(resource_type),
        resource_id=resource_id,
        metadata_=safe_audit_metadata(metadata),
    )
    session.add(entry)
    await session.flush()
    return entry


__all__ = [
    "ACTION_ASSIGNED",
    "ACTION_LIFECYCLE_CHANGED",
    "ACTION_NOTES_CHANGED",
    "ACTION_REASSIGNED",
    "ACTION_TAGS_CHANGED",
    "ACTION_UNASSIGNED",
    "NORMALIZED_ALERT_RESOURCE",
    "normalize_resource_type",
    "record_audit_event",
    "safe_audit_metadata",
]
