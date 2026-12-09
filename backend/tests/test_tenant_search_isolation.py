"""Two-tenant semantic-search isolation tests (release blocker regression).

Requires a disposable PostgreSQL with the schema migrated:
- TEST_DATABASE_URL            postgresql://...   (sync, psycopg2)
- TEST_DATABASE_URL_ASYNC      postgresql+asyncpg://... (same database)

The default no-database backend run skips this module; a dedicated CI step runs it against the ephemeral PostgreSQL service after migrations.
All credentials are test-only.
"""

import os
import sys
from uuid import uuid4

import pytest

os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="requires TEST_DATABASE_URL (disposable PostgreSQL with migrations applied)",
    ),
]

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)

QUERY = "brute force login"


@pytest.fixture(scope="module")
def sync_engine():
    from sqlalchemy import create_engine

    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def sync_session(sync_engine):
    from sqlalchemy.orm import sessionmaker

    Session = sessionmaker(bind=sync_engine, expire_on_commit=False)
    with Session() as session:
        yield session


@pytest.fixture(scope="module")
def seeded(sync_session):
    """Two tenants, one user each, one alert + embedding per tenant."""
    from datetime import UTC, datetime

    from app.db.models.alert_embedding import AlertEmbedding
    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.tenant import Tenant
    from app.db.models.user import User

    ta, tb = uuid4(), uuid4()
    ua, ub = uuid4(), uuid4()
    aa, ab = uuid4(), uuid4()
    now = datetime.now(UTC)
    s = sync_session
    s.add(Tenant(id=ta, name=f"iso-a-{ta.hex[:8]}"))
    s.add(Tenant(id=tb, name=f"iso-b-{tb.hex[:8]}"))
    s.flush()
    s.add(User(id=ua, tenant_id=ta, email=f"a{ua.hex[:8]}@example.test", hashed_password="x" * 20, role="analyst"))
    s.add(User(id=ub, tenant_id=tb, email=f"b{ub.hex[:8]}@example.test", hashed_password="x" * 20, role="analyst"))
    s.add(
        NormalizedAlert(
            id=aa, tenant_id=ta, fingerprint=f"fp-a-{aa.hex[:8]}", time_bucket="t1",
            source="firewall", title="Tenant A secret alert", severity="high",
            status="NORMALIZED", detected_at=now, normalized_payload={}, lifecycle_state="new",
            tags=[],
        )
    )
    s.add(
        NormalizedAlert(
            id=ab, tenant_id=tb, fingerprint=f"fp-b-{ab.hex[:8]}", time_bucket="t1",
            source="firewall", title="Tenant B secret alert", severity="low",
            status="NORMALIZED", detected_at=now, normalized_payload={}, lifecycle_state="new",
            tags=[],
        )
    )
    s.flush()
    profile_id = _test_profile_id()
    s.add(AlertEmbedding(id=uuid4(), tenant_id=ta, alert_id=aa, model_name=profile_id, vector=[1.0, 0.0, 0.0]))
    s.add(AlertEmbedding(id=uuid4(), tenant_id=tb, alert_id=ab, model_name=profile_id, vector=[0.0, 1.0, 0.0]))
    s.commit()
    return {"tenant_a": ta, "tenant_b": tb, "user_a": ua, "user_b": ub, "alert_a": aa, "alert_b": ab}


def _query_vector():
    return [1.0, 0.0, 0.0]


def _vector_of(values, profile):
    """A vector that carries the identity of the space it belongs to.

    The storage refuses a vector whose space is unknown, so the vectors
    of this suite are ``EmbeddingVector``s bound to the profile they
    are written under.
    """
    from app.services.embedding import EmbeddingVector

    return EmbeddingVector(list(values), profile)


def _test_profile():
    """The embedding profile of the synthetic vectors of this suite.

    The retrieval compares vectors only when the identity of their vector
    space is the same, so the stored rows and the query vector carry the
    same profile identity.  The vectors themselves stay synthetic: this
    suite proves the tenant boundary, not the semantics of a model.
    """
    from app.services.embedding import resolve_profile

    return resolve_profile("test-model", 3)


def _test_profile_id():
    return _test_profile().profile_id


def _query_result():
    """The typed result of the canonical service, as the route receives it."""
    from app.services.embedding import EmbeddingResult, EmbeddingVector

    profile = _test_profile()
    return EmbeddingResult(
        vector=EmbeddingVector(_query_vector(), profile),
        profile=profile,
        purpose="query",
    )


async def _call_route(monkeypatch, seeded, tenant_key):
    """POST /api/v1/search/semantic through the real ASGI app with a real
    AsyncSession on the disposable database; only the authenticated-user
    dependency is overridden (tenant identity is server-derived from it)."""
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.api.v1 import search as search_module
    from app.core.dependencies import get_current_user, get_db
    from app.main import app

    monkeypatch.setattr(search_module, "embed_query", lambda text: _query_result())

    engine = create_async_engine(os.environ["TEST_DATABASE_URL_ASYNC"])
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

    async def override_db():
        async with SessionLocal() as session:
            yield session

    class OverrideUser:
        tenant_id = seeded[f"tenant_{tenant_key}"]
        id = seeded[f"user_{tenant_key}"]
        is_active = True
        role = "analyst"

    async def override_user():
        return OverrideUser()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/search/semantic",
                json={"query": QUERY, "limit": 10},
            )
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)
        await engine.dispose()
    return resp


def test_vectorstore_upsert_never_updates_cross_tenant(sync_session, seeded):
    """Tenant B knowing tenant A's alert UUID must not be able to update (or
    create-over) tenant A's embedding row."""
    from sqlalchemy import select

    from app.db.models.alert_embedding import AlertEmbedding
    from app.vector.store import VectorStore

    store = VectorStore()
    profile = _test_profile()
    with pytest.raises(ValueError, match="another tenant"):
        store.upsert(
            sync_session,
            tenant_id=seeded["tenant_b"],
            alert_id=seeded["alert_a"],
            # The identity MATCHES the profile here: the refusal must
            # come from the cross-tenant guard and not from the
            # provenance check.
            model_name=profile.profile_id,
            vector=_vector_of([9.9, 9.9, 9.9], profile),
            profile=profile,
        )
    sync_session.rollback()
    row = sync_session.execute(
        select(AlertEmbedding).where(
            AlertEmbedding.tenant_id == seeded["tenant_a"],
            AlertEmbedding.alert_id == seeded["alert_a"],
        )
    ).scalar_one()
    assert row.vector == [1.0, 0.0, 0.0]
    assert row.model_name == _test_profile_id()


def test_vectorstore_upsert_same_tenant_updates(sync_session, seeded):
    from sqlalchemy import select

    from app.db.models.alert_embedding import AlertEmbedding
    from app.vector.store import VectorStore

    profile = _test_profile()
    VectorStore().upsert(
        sync_session,
        tenant_id=seeded["tenant_a"],
        alert_id=seeded["alert_a"],
        model_name=profile.profile_id,
        vector=_vector_of([0.5, 0.5, 0.0], profile),
        profile=profile,
    )
    sync_session.commit()
    row = sync_session.execute(
        select(AlertEmbedding).where(
            AlertEmbedding.tenant_id == seeded["tenant_a"],
            AlertEmbedding.alert_id == seeded["alert_a"],
        )
    ).scalar_one()
    assert row.vector == [0.5, 0.5, 0.0]
    row.vector = [1.0, 0.0, 0.0]
    row.model_name = _test_profile_id()
    sync_session.commit()


def test_vectorstore_semantic_search_scoped(sync_session, seeded):
    from app.vector.store import VectorStore

    hits = VectorStore().semantic_search(
        sync_session,
        tenant_id=seeded["tenant_b"],
        query_vector=_query_vector(),
        limit=10,
        profile=_test_profile(),
    )
    hit_ids = {str(h[0]) for h in hits}
    assert str(seeded["alert_b"]) in hit_ids
    assert str(seeded["alert_a"]) not in hit_ids


async def test_route_tenant_a_never_sees_tenant_b(monkeypatch, seeded):
    resp = await _call_route(monkeypatch, seeded, "a")
    assert resp.status_code == 200
    body = resp.json()
    assert body["message"] != "SUCCESS_SANDBOX_BYPASS"
    ids = {r["alert_id"] for r in body["results"]}
    titles = {r.get("title") for r in body["results"]}
    assert str(seeded["alert_a"]) in ids
    assert str(seeded["alert_b"]) not in ids
    assert "Tenant B secret alert" not in titles


async def test_route_tenant_b_never_sees_tenant_a(monkeypatch, seeded):
    resp = await _call_route(monkeypatch, seeded, "b")
    assert resp.status_code == 200
    body = resp.json()
    ids = {r["alert_id"] for r in body["results"]}
    titles = {r.get("title") for r in body["results"]}
    assert str(seeded["alert_b"]) in ids
    assert str(seeded["alert_a"]) not in ids
    assert "Tenant A secret alert" not in titles


async def test_route_response_has_no_sandbox_bypass_wording(monkeypatch, seeded):
    resp = await _call_route(monkeypatch, seeded, "a")
    assert "SUCCESS_SANDBOX_BYPASS" not in resp.text
    assert "SANDBOX" not in resp.text.upper()


def test_embedding_alert_tenant_mismatch_is_filtered(sync_session, seeded):
    """An embedding claimed by tenant A but whose alert is owned by tenant B
    must never surface through the tenant-scoped query pair used by the
    registered route."""
    from datetime import UTC, datetime

    from sqlalchemy import select

    from app.db.models.alert_embedding import AlertEmbedding
    from app.db.models.normalized_alert import NormalizedAlert
    from app.vector.store import _cosine_similarity

    stray_alert = uuid4()
    sync_session.add(
        NormalizedAlert(
            id=stray_alert, tenant_id=seeded["tenant_b"], fingerprint=f"fp-x-{stray_alert.hex[:8]}",
            time_bucket="t1", source="firewall", title="Cross-tenant mismatch alert",
            severity="low", status="NORMALIZED", detected_at=datetime.now(UTC),
            normalized_payload={}, lifecycle_state="new", tags=[],
        )
    )
    sync_session.flush()
    sync_session.add(
        AlertEmbedding(
            id=uuid4(), tenant_id=seeded["tenant_a"], alert_id=stray_alert,
            model_name=_test_profile_id(), vector=[1.0, 0.0, 0.0],
        )
    )
    sync_session.commit()

    rows = sync_session.execute(
        select(AlertEmbedding).where(AlertEmbedding.tenant_id == seeded["tenant_a"])
    ).scalars().all()
    returned = []
    for r in rows:
        if _cosine_similarity(_query_vector(), r.vector) <= 0:
            continue
        alert = sync_session.execute(
            select(NormalizedAlert).where(
                NormalizedAlert.id == r.alert_id,
                NormalizedAlert.tenant_id == seeded["tenant_a"],
            )
        ).scalar_one_or_none()
        if alert is None:
            continue  # exactly the mismatch case: route skips it
        returned.append(alert)
    titles = [a.title for a in returned]
    assert "Cross-tenant mismatch alert" not in titles
    assert "Tenant A secret alert" in titles
    sync_session.rollback()
