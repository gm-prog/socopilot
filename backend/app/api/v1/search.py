from fastapi import APIRouter
from pydantic import BaseModel
from uuid import UUID
from typing import Optional

from sqlalchemy import select

from app.core.dependencies import CurrentUserDep, DbSession, TenantDep
from app.services.embedding import get_embedding
from app.db.models.alert_embedding import AlertEmbedding
from app.db.models.normalized_alert import NormalizedAlert

router = APIRouter(prefix="/search", tags=["search"])

class SemanticSearchRequest(BaseModel):
    query: str
    limit: int = 5

class SemanticSearchResult(BaseModel):
    alert_id: UUID
    score: float
    title: Optional[str] = None

class SemanticSearchResponse(BaseModel):
    results: list[SemanticSearchResult]
    message: str = "Success"

@router.post("/semantic", response_model=SemanticSearchResponse)
async def semantic_search(
    body: SemanticSearchRequest,
    db: DbSession,
    tenant_id: TenantDep,
    current_user: CurrentUserDep,
) -> SemanticSearchResponse:
    """Tenant-scoped semantic search over alert embeddings.

    Tenant identity comes exclusively from the authenticated user
    (TenantDep -> get_current_user); the request body cannot override it.
    Both the embedding query and the alert fetch carry explicit tenant_id
    predicates, and a result is only returned when the embedding's
    referenced alert belongs to the same tenant.
    """
    from app.vector.store import _cosine_similarity

    tenant_uuid = UUID(str(tenant_id))

    vector = get_embedding(body.query)
    if not vector:
        return SemanticSearchResponse(results=[], message="Embedding generation failed")

    # Explicit tenant predicate: never scan other tenants' embeddings.
    res = await db.execute(
        select(AlertEmbedding).where(AlertEmbedding.tenant_id == tenant_uuid)
    )
    rows = res.scalars().all()

    scored = []
    for row in rows:
        db_vector = row.vector
        if isinstance(db_vector, str):
            import json
            db_vector = json.loads(db_vector)

        score = _cosine_similarity(vector, db_vector)
        scored.append((row.alert_id, score))

    scored.sort(key=lambda x: x[1], reverse=True)
    matches = scored[: body.limit]

    results: list[SemanticSearchResult] = []
    for alert_id, score in matches:
        # Tenant-scoped alert fetch (no unscoped Session.get): both the id
        # and the tenant must match, and the embedding's referenced alert
        # must belong to the requesting tenant before any metadata is
        # returned.
        alert = (
            await db.execute(
                select(NormalizedAlert).where(
                    NormalizedAlert.id == alert_id,
                    NormalizedAlert.tenant_id == tenant_uuid,
                )
            )
        ).scalar_one_or_none()
        if alert is None:
            # Embedding/alert tenant mismatch: never leak that the id exists.
            continue
        results.append(
            SemanticSearchResult(
                alert_id=alert_id,
                score=round(score, 4),
                title=alert.title,
            )
        )

    return SemanticSearchResponse(results=results)
