"""Elasticsearch client abstraction — disabled until Phase 2."""

from abc import ABC, abstractmethod

from app.core.config import get_settings


class SearchBackend(ABC):
    @abstractmethod
    async def status(self) -> dict:
        pass

    @abstractmethod
    async def index_alert(self, alert_id: str, document: dict) -> str | None:
        pass

    @abstractmethod
    async def search_alerts(self, query: dict, limit: int = 50) -> list[dict]:
        pass


class PostgreSQLSearchBackend(SearchBackend):
    """Alerts stored and queried via PostgreSQL.

    This is the backend returned by ``get_search_backend()`` whenever
    OpenSearch/Elasticsearch are disabled, so it is the one most deployments
    actually hit. It used to return ``[]`` unconditionally, which made search
    look healthy while it could never match anything; it now runs a real
    tenant-scoped keyword query over ``normalized_alerts``.
    """

    async def status(self) -> dict:
        return {
            "backend": "postgresql",
            "enabled": True,
            "message": "Primary search backend (Elasticsearch disabled)",
        }

    async def index_alert(self, alert_id: str, document: dict) -> str | None:
        # Alerts are written to PostgreSQL by the ingest pipeline, so there is
        # nothing to index here.
        return None

    async def search_alerts(self, query: dict, limit: int = 50) -> list[dict]:
        """Tenant-scoped ILIKE search over normalized_alerts.

        Args:
            query: dict with ``q`` (search text) and ``tenant_id``. ``tenant_id``
                is mandatory — refusing an unscoped query is deliberate, since
                an empty tenant filter would leak alerts across tenants.
        """
        # Imported lazily: this module is imported by app startup and by Celery
        # workers, and pulling in the async engine at module scope would create
        # it in processes that never use it.
        from uuid import UUID

        from sqlalchemy import or_, select

        from app.core.logging import get_logger
        from app.db.models.normalized_alert import NormalizedAlert
        from app.db.session import AsyncSessionLocal

        logger = get_logger(__name__)

        body = query or {}
        text = str(body.get("q", "") or "").strip()
        tenant_id = body.get("tenant_id")

        if not tenant_id or not str(tenant_id).strip():
            raise ValueError("tenant_id is mandatory for PostgreSQL search")

        if not text:
            return []

        try:
            tenant_uuid = UUID(str(tenant_id))
        except (ValueError, AttributeError, TypeError) as exc:
            raise ValueError("tenant_id must be a valid UUID") from exc

        pattern = f"%{text}%"

        stmt = (
            select(NormalizedAlert)
            .where(
                NormalizedAlert.tenant_id == tenant_uuid,
                or_(
                    NormalizedAlert.title.ilike(pattern),
                    NormalizedAlert.description.ilike(pattern),
                ),
            )
            .order_by(NormalizedAlert.detected_at.desc())
            .limit(limit)
        )

        try:
            async with AsyncSessionLocal() as session:
                rows = (await session.execute(stmt)).scalars().all()
        except Exception as exc:
            logger.warning("postgres_search_failed", error=str(exc))
            return []

        return [
            {
                "alert_id": str(row.id),
                "title": row.title,
                "description": row.description,
                "severity": row.severity,
                "status": row.status,
                "detected_at": row.detected_at.isoformat() if row.detected_at else None,
            }
            for row in rows
        ]


class ElasticsearchClient(SearchBackend):
    """Phase 2 implementation stub."""

    def __init__(self) -> None:
        settings = get_settings()
        self.enabled = settings.elasticsearch_enabled
        self.url = settings.elasticsearch_url
        self._fallback = PostgreSQLSearchBackend()

    async def status(self) -> dict:
        if not self.enabled:
            return await self._fallback.status()
        return {
            "backend": "elasticsearch",
            "enabled": True,
            "url": self.url,
            "message": "Not implemented in Phase 0",
        }

    async def index_alert(self, alert_id: str, document: dict) -> str | None:
        if not self.enabled:
            return None
        raise NotImplementedError("Elasticsearch indexing available in Phase 2")

    async def search_alerts(self, query: dict, limit: int = 50) -> list[dict]:
        if not self.enabled:
            return await self._fallback.search_alerts(query, limit)
        raise NotImplementedError("Elasticsearch search available in Phase 2")
