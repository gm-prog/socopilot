"""Create enrichment jobs idempotently — decoupled from ingest.

Logical identity: (tenant_id, alert_id, provider, ioc_type, ioc_value);
the no-supported-IOC case uses NULL for both IOC fields and is unique per
(tenant_id, alert_id, provider). Uniqueness is enforced by partial unique
indexes in PostgreSQL (see app.db.models.enrichment); the SELECT-first path
below is only a fast path.

Contract
--------
``create_jobs()`` returns ALL logical jobs for the requested identities —
pre-existing rows in any state plus newly created ones — and never mutates
existing rows. Callers decide dispatchability (the dispatch task publishes
only ``pending`` jobs that still have an open outbox row). Concurrency:
races are resolved by ``begin_nested()`` savepoints for already-committed
winners; a loser at outer COMMIT time (two transactions flushed the same
new identity concurrently) surfaces IntegrityError to the caller, which the
dispatch task resolves by retrying once against the committed winner.
"""

import logging
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models.alert_ioc import AlertIOC
from app.db.models.enrichment import EnrichmentJob
from app.db.models.normalized_alert import NormalizedAlert
from app.enrichment.providers import PROVIDER_REGISTRY

logger = logging.getLogger(__name__)


class EnrichmentDispatcher:
    """Dispatch enrichment jobs for extracted IOCs (idempotent)."""

    DEFAULT_PROVIDERS = ("abuseipdb",)

    def create_jobs(
        self,
        session: Session,
        tenant_id: UUID,
        alert_id: UUID,
        providers: tuple[str, ...] | None = None,
    ) -> list[EnrichmentJob]:
        # Tenant gate: the alert must exist and belong to the supplied
        # tenant before any job is created. Not-found and cross-tenant are
        # deliberately indistinguishable here (both return []).
        alert_exists = session.execute(
            select(NormalizedAlert.id).where(
                NormalizedAlert.id == alert_id,
                NormalizedAlert.tenant_id == tenant_id,
            )
        ).scalar_one_or_none()
        if alert_exists is None:
            logger.warning(
                "enrichment_dispatch_alert_not_found tenant_id=%s alert_id=%s",
                tenant_id,
                alert_id,
            )
            return []

        provider_names = providers or self.DEFAULT_PROVIDERS
        iocs = list(
            session.execute(
                select(AlertIOC).where(
                    AlertIOC.alert_id == alert_id,
                    AlertIOC.tenant_id == tenant_id,
                )
            ).scalars()
        )
        jobs: list[EnrichmentJob] = []

        for provider_name in provider_names:
            if provider_name not in PROVIDER_REGISTRY:
                continue
            provider = PROVIDER_REGISTRY[provider_name]()
            matched = [ioc for ioc in iocs if provider.supports(ioc.ioc_type)]
            if not matched:
                jobs.append(
                    self._get_or_create_job(
                        session, tenant_id, alert_id, provider_name, None, None,
                        default_status="skipped",
                    )
                )
                continue
            for ioc in matched[:5]:
                jobs.append(
                    self._get_or_create_job(
                        session, tenant_id, alert_id, provider_name,
                        ioc.ioc_type, ioc.ioc_value,
                    )
                )
        session.flush()
        return jobs

    @staticmethod
    def _find_job(
        session: Session,
        tenant_id: UUID,
        alert_id: UUID,
        provider: str,
        ioc_type: str | None,
        ioc_value: str | None,
    ) -> EnrichmentJob | None:
        # NULL-aware identity predicate (SQL `IS NOT DISTINCT FROM` semantics).
        conditions = [
            EnrichmentJob.tenant_id == tenant_id,
            EnrichmentJob.alert_id == alert_id,
            EnrichmentJob.provider == provider,
            EnrichmentJob.ioc_type.is_(None) if ioc_type is None else EnrichmentJob.ioc_type == ioc_type,
            EnrichmentJob.ioc_value.is_(None) if ioc_value is None else EnrichmentJob.ioc_value == ioc_value,
        ]
        return session.execute(select(EnrichmentJob).where(*conditions)).scalar_one_or_none()

    def _get_or_create_job(
        self,
        session: Session,
        tenant_id: UUID,
        alert_id: UUID,
        provider: str,
        ioc_type: str | None,
        ioc_value: str | None,
        default_status: str = "pending",
    ) -> EnrichmentJob:
        """Idempotent get-or-create keyed on the full logical identity.

        The SELECT-first fast path handles the common case; the flush-time
        race (two transactions creating the same new identity) is resolved
        inside a SAVEPOINT so one loser can adopt the committed winner
        without aborting the outer transaction.
        """
        existing = self._find_job(session, tenant_id, alert_id, provider, ioc_type, ioc_value)
        if existing is not None:
            return existing

        nested = session.begin_nested()
        try:
            job = EnrichmentJob(
                tenant_id=tenant_id,
                alert_id=alert_id,
                provider=provider,
                status=default_status,
                ioc_type=ioc_type,
                ioc_value=ioc_value,
            )
            session.add(job)
            session.flush()
            nested.commit()
            return job
        except IntegrityError:
            # A concurrent transaction committed the same identity first:
            # roll back to the savepoint and adopt the committed winner.
            nested.rollback()
            winner = self._find_job(session, tenant_id, alert_id, provider, ioc_type, ioc_value)
            if winner is not None:
                return winner
            raise
