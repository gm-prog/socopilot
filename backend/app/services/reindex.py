"""Re-indexing of alert embeddings after an embedding-profile change.

An embedding profile is part of the identity of a vector: when the
provider, the model tag, the dimension or the preprocessing changes, the
stored vectors belong to a *different* vector space and must not be
compared with a query of the new space.  The search endpoint refuses to
score them (``409 index_not_ready``) instead of returning a wrong
ranking, so the old vectors are harmless -- but the tenant has no usable
semantic search until its alerts are embedded again.

This module provides the safe way to do that:

* **tenant-scoped** at every read and every write;
* **idempotent** -- the target is the existing ``alert_embeddings`` row
  (one row per alert, unique on ``alert_id``), so a second run over the
  same alert overwrites the same row;
* **resumable** -- the plan selects the alerts whose stored profile is
  not the active one, so an interrupted run continues where it stopped;
* **bounded** -- the work is processed in batches, and a failure of the
  provider leaves the previous vector untouched;
* **non-destructive** -- nothing is deleted.  A vector is replaced only
  when its replacement is committed in the same transaction.

The module deliberately contains no bulk delete and no migration: the
re-index is an operational run, never part of an Alembic upgrade or of
an API request.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models.alert_embedding import AlertEmbedding
from app.db.models.normalized_alert import NormalizedAlert
from app.services.embedding import (
    EmbeddingContractError,
    EmbeddingProfile,
    alert_document_text,
    embed_document,
)
from app.vector.store import VectorProvenanceMismatch, VectorStore

logger = get_logger(__name__)


@dataclass(frozen=True)
class ReindexTarget:
    """One alert whose stored vector does not belong to the active profile."""

    tenant_id: UUID
    alert_id: UUID
    title: str
    description: str | None


@dataclass(frozen=True)
class ReindexReport:
    """The outcome of one re-index run."""

    planned: int
    embedded: int
    skipped: int
    failed: int

    @property
    def ok(self) -> bool:
        return self.failed == 0


def plan_reindex(
    session: Session,
    *,
    profile: EmbeddingProfile,
    tenant_id: UUID | None = None,
    batch_size: int = 100,
    limit: int | None = None,
) -> list[ReindexTarget]:
    """The alerts whose stored vector is missing or belongs to another profile.

    The selection is tenant-scoped: with ``tenant_id`` the plan covers
    exactly that tenant, without it every tenant of the deployment -- but
    each row keeps its own tenant and is written under it.
    """
    if batch_size <= 0:
        raise ValueError("the batch size must be positive")

    stmt = _reindex_plan_statement(
        profile, tenant_id=tenant_id, batch_size=batch_size, limit=limit
    )
    rows = session.execute(stmt).all()
    return [
        ReindexTarget(
            tenant_id=row.tenant_id,
            alert_id=row.id,
            title=row.title or "",
            description=row.description,
        )
        for row in rows
    ]


def _reindex_predicates(
    profile: EmbeddingProfile,
    tenant_id: UUID | None,
) -> list:
    """The predicates of the re-index selection.

    The plan and the estimate share them, so the dry-run number can never
    describe a different set of alerts than the run itself.
    """
    predicates = [
        (AlertEmbedding.id.is_(None))
        | (AlertEmbedding.model_name != profile.profile_id)
    ]
    if tenant_id is not None:
        predicates.append(NormalizedAlert.tenant_id == tenant_id)
    return predicates


def _reindex_join():
    """The join between an alert and its stored embedding (tenant-scoped)."""
    return (
        AlertEmbedding,
        (AlertEmbedding.alert_id == NormalizedAlert.id)
        & (AlertEmbedding.tenant_id == NormalizedAlert.tenant_id),
    )


def _reindex_plan_statement(
    profile: EmbeddingProfile,
    *,
    tenant_id: UUID | None = None,
    batch_size: int = 100,
    limit: int | None = None,
):
    """The statement that selects the alerts to re-embed."""
    stmt = (
        select(
            NormalizedAlert.id,
            NormalizedAlert.tenant_id,
            NormalizedAlert.title,
            NormalizedAlert.description,
            AlertEmbedding.model_name,
        )
        .outerjoin(*_reindex_join())
        .where(*_reindex_predicates(profile, tenant_id))
        .order_by(NormalizedAlert.tenant_id, NormalizedAlert.id)
    )
    return stmt.limit(batch_size if limit is None else min(batch_size, limit))


def _reindex_count_statement(
    profile: EmbeddingProfile,
    *,
    tenant_id: UUID | None = None,
):
    """The statement that counts the alerts to re-embed.

    A ``COUNT(*)`` in the database, not a materialization of every id:
    the estimate of a dry run must not load the whole alert population
    into the memory of the process.
    """
    return (
        select(func.count())
        .select_from(NormalizedAlert)
        .outerjoin(*_reindex_join())
        .where(*_reindex_predicates(profile, tenant_id))
    )


def count_reindex_targets(
    session: Session,
    *,
    profile: EmbeddingProfile,
    tenant_id: UUID | None = None,
) -> int:
    """The number of alerts the plan would select (the dry-run estimate)."""
    stmt = _reindex_count_statement(profile, tenant_id=tenant_id)
    return int(session.execute(stmt).scalar_one())


def reindex_batch(
    session: Session,
    targets: Iterable[ReindexTarget],
    *,
    profile: EmbeddingProfile,
    embed=None,
) -> ReindexReport:
    """Embed and store the given alerts under the active profile.

    ``embed`` is the embedding function (injectable for tests); by default
    it is the canonical document embedding of the embedding service.

    Every alert is processed in its own transaction: a provider failure
    leaves the previous vector of that alert untouched, and the other
    alerts of the batch are still processed.  The function returns the
    report of the batch; it never deletes anything.

    A vector is only written when its provenance is **proved**: the
    result must name a profile, that profile must be the profile the
    run was asked to write, and the vector must carry the very same
    identity.  A mismatch is a failed alert, not an embedded one: the
    previous vector stays untouched and the alert is retried by the
    next run.
    """
    if embed is None:

        def embed(text: str):  # type: ignore[misc]
            return embed_document(text)

    planned = 0
    embedded = 0
    skipped = 0
    failed = 0

    for target in targets:
        planned += 1
        text = alert_document_text(target.title, target.description)
        try:
            result = embed(text)
        except EmbeddingContractError:
            # The provider is unavailable or violated the contract.  The
            # previous vector stays; the alert is retried by the next run.
            failed += 1
            continue

        mismatch = _provenance_mismatch(result, profile)
        if mismatch is not None:
            # The answer does not belong to the vector space this run
            # writes.  Publishing it would replace a vector of the old
            # space with a vector of an unknown one under the identity of
            # the new one -- so nothing is written and the alert counts
            # as failed.
            logger.warning(
                "reindex_vector_provenance_mismatch alert_id=%s reason=%s",
                target.alert_id,
                mismatch,
            )
            failed += 1
            continue

        try:
            VectorStore().upsert(
                session,
                tenant_id=target.tenant_id,
                alert_id=target.alert_id,
                model_name=profile.profile_id,
                vector=result.vector,
                profile=profile,
            )
        except VectorProvenanceMismatch as exc:
            # The storage refused the vector -- the same provenance
            # question, asked a second time at the boundary that must
            # not be crossed.  The refusal happens before any statement,
            # so the previous vector is still untouched.
            logger.warning(
                "reindex_vector_provenance_mismatch alert_id=%s reason=%s",
                target.alert_id,
                exc,
            )
            failed += 1
            continue
        session.commit()
        embedded += 1

    return ReindexReport(
        planned=planned, embedded=embedded, skipped=skipped, failed=failed
    )


def _provenance_mismatch(result, profile: EmbeddingProfile) -> str | None:
    """Why ``result`` may not be written under ``profile`` -- or ``None``.

    Three identities have to agree before a vector is published: the
    identity of the *result*, the identity the *vector* carries, and
    the identity of the profile the *run* was asked to write.  They are
    compared by ``profile_id`` -- the stable identity of a vector space
    -- and never by object identity.

    The check lives here, before the write, so that a mismatch is a
    failed alert with an untouched previous vector instead of a row that
    claims to hold a vector of a space it does not hold.
    """
    result_profile_id = getattr(getattr(result, "profile", None), "profile_id", None)
    if not result_profile_id:
        return "the embedding result does not name the vector space it belongs to"
    if result_profile_id != profile.profile_id:
        return (
            f"the embedding result belongs to the vector space "
            f"{result_profile_id!r}, the run writes {profile.profile_id!r}"
        )
    vector_profile_id = getattr(
        getattr(getattr(result, "vector", None), "profile", None), "profile_id", None
    )
    if not vector_profile_id:
        return "the embedded vector does not name the vector space it belongs to"
    if vector_profile_id != result_profile_id:
        return (
            f"the embedded vector belongs to the vector space "
            f"{vector_profile_id!r}, the result names {result_profile_id!r}"
        )
    return None
