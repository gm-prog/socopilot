from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from app.core.dependencies import CurrentUserDep, DbSession, TenantDep
from app.core.logging import get_logger
from app.services.ollama_client import OllamaClient
from app.db.models.alert_embedding import AlertEmbedding

router = APIRouter(prefix="/search", tags=["search"])
logger = get_logger(__name__)

# Message codes returned in the response body. The frontend renders this JSON
# verbatim, so a degraded run must be visibly different from "no matches".
EMBEDDING_UNAVAILABLE = "EMBEDDING_SERVICE_UNAVAILABLE"
QUERY_FAILED = "SEARCH_QUERY_FAILED"


class SemanticSearchRequest(BaseModel):
    query: str
    limit: int = 5


class SemanticSearchResult(BaseModel):
    alert_id: str
    score: float


class SemanticSearchResponse(BaseModel):
    results: list[SemanticSearchResult]
    message: str


@router.post("/semantic", response_model=SemanticSearchResponse)
async def semantic_search(
    body: SemanticSearchRequest,
    db: DbSession,
    tenant_id: TenantDep,
    current_user: CurrentUserDep,
):
    # Previously this swallowed every error and substituted a zero vector, then
    # still ran the pgvector query. Cosine distance against a zero vector is
    # undefined, so a broken embedding service silently returned arbitrary
    # alerts ranked by NaN — reported as "SUCCESS". Fail loudly instead.
    try:
        async with OllamaClient() as client:
            query_vector = await client.get_embedding(body.query)

        if not query_vector:
            logger.warning("semantic_search_empty_embedding", query_len=len(body.query))
            return SemanticSearchResponse(results=[], message=EMBEDDING_UNAVAILABLE)

        distance_col = AlertEmbedding.embedding.cosine_distance(query_vector)

        stmt = (
            select(AlertEmbedding.alert_id, distance_col.label("distance"))
            .where(AlertEmbedding.tenant_id == str(tenant_id))
            .order_by(distance_col.asc())
            .limit(body.limit)
        )

        res = await db.execute(stmt)
        rows = res.all()

    except Exception as exc:
        # Covers both embedding failures and vector-query failures (e.g. an
        # embedding dimension mismatch between the model and AlertEmbedding).
        logger.warning(
            "semantic_search_unavailable",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return SemanticSearchResponse(results=[], message=EMBEDDING_UNAVAILABLE)

    if not rows:
        return SemanticSearchResponse(results=[], message="SUCCESS")

    results = [
        SemanticSearchResult(
            alert_id=str(row.alert_id),
            score=round(1.0 - float(row.distance), 4),
        )
        for row in rows
    ]

    return SemanticSearchResponse(results=results, message="SUCCESS")
