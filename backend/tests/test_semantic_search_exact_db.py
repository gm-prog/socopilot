"""Stage B: the exact SQL retrieval of the semantic search.

These tests run against a **real PostgreSQL with pgvector** -- the
asynchronous route is exercised through the real ASGI application on a
real ``AsyncSession`` over ``postgresql+asyncpg``, because the whole
point of this stage is that the ranking moved into the database.  A
mocked session would prove nothing about the SQL.

Requires a disposable PostgreSQL with the schema migrated:
- TEST_DATABASE_URL            postgresql://...   (sync, psycopg2)
- TEST_DATABASE_URL_ASYNC      postgresql+asyncpg://... (same database)

The default no-database backend run skips this module.

What is proven here
-------------------
* the exact path reproduces the legacy ranking (order, ties, scores);
* the rollout rule: a tenant that is not fully converted is served by the
  **complete** legacy path, never by a mixture;
* the tenant fence: a malformed cross-tenant row neither leaks nor
  consumes one of the K slots;
* the zero-vector semantics, including the order against negative
  scores;
* the profile and dimension rules;
* that the exact path issues a **constant** number of statements --
  there is no N+1.
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime
from uuid import UUID, uuid4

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

#: The dimension of the synthetic vector space of this suite.
DIM = 3

#: The vectors of the suite.  They are deterministic fakes: they prove
#: the *retrieval algorithm and the contract*, not the quality of a model.
#:
#: Every component is exactly representable as a float32, because pgvector
#: stores the typed column as float32 while the legacy column holds
#: float64.  With exactly representable values the two paths compute the
#: same number, so the parity assertion below is exact and not a
#: tolerance.
QUERY = [1.0, 0.0, 0.0]
ORTHOGONAL = [0.0, 1.0, 0.0]
OPPOSITE = [-1.0, 0.0, 0.0]
ZERO = [0.0, 0.0, 0.0]
SAME = [0.5, 0.5, 0.0]

#: The vectors of the fully converted tenant, in no particular order.
#: Their scores are spread over the whole range, and every one of them
#: is far enough from a rounding boundary for the float32/float64
#: representation to be irrelevant.
FULL_VECTORS = [
    ("full_top", QUERY),
    ("full_second", SAME),
    ("full_third", [0.75, 0.25, 0.0]),
    ("full_fourth", [0.5, 0.75, 0.0]),
    ("full_fifth", [2.0, 1.0, 0.0]),
    ("full_sixth", [1.0, 2.0, 0.0]),
    ("full_seventh", [3.0, 1.0, 0.0]),
    ("full_eighth", [0.25, 0.75, 0.0]),
    ("full_ninth", [-0.5, 0.5, 0.0]),
    ("full_tenth", [0.5, 0.5, 0.5]),
    ("full_eleventh", [1.0, 1.0, 1.0]),
    ("full_twelfth", [0.0, 0.0, 1.0]),
    # A zero-norm vector: its score is 0.0.
    ("full_zero", ZERO),
    # A negative score: it ranks *below* the zero vector.
    ("full_negative", OPPOSITE),
    # Two rows with the very same distance: the tie-break is the alert id.
    ("full_tie_a", ORTHOGONAL),
    ("full_tie_b", ORTHOGONAL),
]

#: The number of tied rows of the tenant that proves the limit.
MANY_ROWS = 60


def _profile():
    from app.services.embedding import resolve_profile

    return resolve_profile("test-model", DIM)


def _other_profile():
    """A profile of the same dimension but a different vector space."""
    from app.services.embedding import resolve_profile

    return resolve_profile("other-model", DIM)


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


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
    """Six tenants, each in a different state of the rollout.

    ``full``       every row carries its typed vector
    ``many``       many tied rows, to prove the limit and the tie-break
    ``partial``    one row of the current profile is not converted yet
    ``other``      every row belongs to another vector space
    ``mismatch``   one row claims an alert of another tenant
    ``empty``      nothing indexed at all
    """
    from app.db.models.alert_embedding import AlertEmbedding
    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.tenant import Tenant

    profile = _profile()
    other_profile = _other_profile()
    now = datetime.now(UTC)
    s = sync_session

    names = ("full", "many", "partial", "other", "mismatch", "empty")
    tenants = {name: uuid4() for name in names}
    for name, tid in tenants.items():
        s.add(Tenant(id=tid, name=f"stageb-{name}-{tid.hex[:8]}"))
    s.flush()

    def add_alert(tenant_id: UUID, title: str, alert_id: UUID | None = None) -> UUID:
        alert_id = alert_id or uuid4()
        s.add(
            NormalizedAlert(
                id=alert_id,
                tenant_id=tenant_id,
                # The full id, so that two fixed ids never share a
                # fingerprint (the alert table's unique constraint is
                # (tenant_id, fingerprint, time_bucket)).
                fingerprint=f"fp-{alert_id.hex}",
                time_bucket="stageb",
                source="firewall",
                title=title,
                severity="medium",
                status="NORMALIZED",
                detected_at=now,
                normalized_payload={},
                lifecycle_state="new",
                tags=[],
            )
        )
        return alert_id

    def add_embedding(tenant_id: UUID, alert_id: UUID, vector, *, typed=True, model_name=None):
        s.add(
            AlertEmbedding(
                id=uuid4(),
                tenant_id=tenant_id,
                alert_id=alert_id,
                model_name=model_name or profile.profile_id,
                vector=list(vector),
                embedding_v=list(vector) if typed else None,
            )
        )

    alerts: dict[str, UUID] = {}

    # -- the fully converted tenant -------------------------------------
    # The two tied rows are created separately: they get *fixed* ids,
    # and they are inserted in the opposite order of their ids.  The
    # insertion order is therefore provably different from the
    # alert-id order, so a tie-break that relies on the insertion order
    # cannot pass by accident.
    for key, vector in FULL_VECTORS:
        if key in ("full_tie_a", "full_tie_b"):
            continue
        alerts[key] = add_alert(tenants["full"], key)
    # The ids share a random base and differ in their last byte, so
    # that they are unique (the suite may run against a database that
    # already holds rows) and the order is still fixed.
    tie_base = (uuid4().int >> 8) << 8
    alerts["full_tie_a"] = add_alert(
        tenants["full"], "full tie a", UUID(int=tie_base | 2)
    )
    alerts["full_tie_b"] = add_alert(
        tenants["full"], "full tie b", UUID(int=tie_base | 1)
    )
    s.flush()
    for key, vector in FULL_VECTORS:
        add_embedding(tenants["full"], alerts[key], vector)

    # -- the tenant with many tied rows ----------------------------------
    for index in range(MANY_ROWS):
        key = f"many_{index:03d}"
        alerts[key] = add_alert(tenants["many"], key)
    s.flush()
    for index in range(MANY_ROWS):
        add_embedding(tenants["many"], alerts[f"many_{index:03d}"], QUERY)

    # -- the partially converted tenant ----------------------------------
    alerts["partial_typed"] = add_alert(tenants["partial"], "partial typed")
    alerts["partial_untyped"] = add_alert(tenants["partial"], "partial untyped")
    s.flush()
    add_embedding(tenants["partial"], alerts["partial_typed"], QUERY)
    # This row has no typed vector yet: the whole tenant is served by the
    # legacy path until the backfill converted it.
    add_embedding(tenants["partial"], alerts["partial_untyped"], SAME, typed=False)

    # -- the tenant of another vector space ------------------------------
    alerts["other"] = add_alert(tenants["other"], "other profile")
    s.flush()
    add_embedding(
        tenants["other"], alerts["other"], QUERY, model_name=other_profile.profile_id
    )

    # -- the malformed cross-tenant row ----------------------------------
    alerts["mismatch_alert"] = add_alert(tenants["mismatch"], "mismatch good")
    alerts["foreign_alert"] = add_alert(tenants["full"], "foreign alert")
    s.flush()
    # The legitimate row of the tenant is a *worse* match than the
    # malformed one, so that a ranking that ignores the tenant fence
    # cannot pass by accident: the malformed row would take the first
    # slot.
    add_embedding(tenants["mismatch"], alerts["mismatch_alert"], SAME)
    # The embedding claims an alert that belongs to the *other* tenant.
    add_embedding(tenants["mismatch"], alerts["foreign_alert"], QUERY)

    s.commit()
    return {
        "tenants": tenants,
        "alerts": alerts,
        "profile_id": profile.profile_id,
        "other_profile_id": other_profile.profile_id,
    }


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _query_result(vector=None):
    """The typed result of the canonical service, as the route receives it."""
    from app.services.embedding import EmbeddingResult, EmbeddingVector

    profile = _profile()
    return EmbeddingResult(
        vector=EmbeddingVector(list(vector or QUERY), profile),
        profile=profile,
        purpose="query",
    )


class _Recorder:
    """Records the statements the route sends to the database."""

    def __init__(self):
        self.statements: list[str] = []
        self._before = None

    def install(self, engine) -> None:
        from sqlalchemy import event

        def _before(conn, cursor, statement, parameters, context, executemany):
            self.statements.append(statement)

        self._before = _before
        event.listen(engine.sync_engine, "before_cursor_execute", _before)

    def remove(self, engine) -> None:
        from sqlalchemy import event

        if self._before is not None:
            event.remove(engine.sync_engine, "before_cursor_execute", self._before)
            self._before = None

    @property
    def kinds(self) -> list[str]:
        kinds = []
        for statement in self.statements:
            if "FILTER (WHERE" in statement:
                kinds.append("readiness")
            elif "<=>" in statement:
                kinds.append("exact_rank")
            elif "vector_dims" in statement:
                # The compatibility check of the empty-ranking branch:
                # it counts the comparable rows of the tenant.
                kinds.append("compatibility_check")
            elif "FROM alert_embeddings" in statement:
                kinds.append("legacy_embeddings")
            elif "FROM normalized_alerts" in statement:
                kinds.append("alert_fetch")
            else:
                kinds.append("other")
        return kinds


@pytest.fixture
def async_client_factory():
    """Build a client against the real ASGI app on a real AsyncSession."""
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.dependencies import get_current_user, get_db
    from app.main import app

    async def _call(monkeypatch, tenant_id, *, limit=10, vector=None, recorder=None, embed=None):
        engine = create_async_engine(os.environ["TEST_DATABASE_URL_ASYNC"])
        SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

        async def override_db():
            async with SessionLocal() as session:
                yield session

        class OverrideUser:
            id = uuid4()
            is_active = True
            role = "analyst"

        # The class body cannot read the enclosing name, so the tenant is
        # bound after the class was created.
        OverrideUser.tenant_id = tenant_id

        async def override_user():
            return OverrideUser()

        monkeypatch.setattr(
            "app.api.v1.search.embed_query",
            embed if embed is not None else (lambda text: _query_result(vector)),
        )
        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_current_user] = override_user
        if recorder is not None:
            recorder.install(engine)
        try:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/api/v1/search/semantic",
                    json={"query": "brute force login", "limit": limit},
                )
        finally:
            if recorder is not None:
                recorder.remove(engine)
            app.dependency_overrides.pop(get_db, None)
            app.dependency_overrides.pop(get_current_user, None)
            await engine.dispose()
        return resp

    return _call


def _legacy_scores(sync_session, tenant_id, vector=None, profile_id=None):
    """The reference ranking: the legacy path, computed in Python."""
    from sqlalchemy import select

    from app.db.models.alert_embedding import AlertEmbedding
    from app.vector.store import score_candidates

    rows = sync_session.execute(
        select(AlertEmbedding).where(AlertEmbedding.tenant_id == tenant_id)
    ).scalars().all()
    return score_candidates(
        rows, list(vector or QUERY), profile_id or _profile().profile_id
    )


# ---------------------------------------------------------------------------
# A. the exact path and the legacy path agree
# ---------------------------------------------------------------------------


async def test_the_exact_path_reproduces_the_legacy_ranking(
    monkeypatch, seeded, sync_session, async_client_factory
):
    """A fully converted tenant gets the same order and the same scores."""
    tenant = seeded["tenants"]["full"]
    limit = 50
    resp = await async_client_factory(monkeypatch, tenant, limit=limit)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    legacy = _legacy_scores(sync_session, tenant)[:limit]
    assert [str(alert_id) for alert_id, _ in legacy] == [
        r["alert_id"] for r in body["results"]
    ]
    assert [round(score, 4) for _, score in legacy] == [
        r["score"] for r in body["results"]
    ]


async def test_the_exact_path_is_taken_for_a_fully_converted_tenant(
    monkeypatch, seeded, async_client_factory
):
    tenant = seeded["tenants"]["full"]
    recorder = _Recorder()
    resp = await async_client_factory(
        monkeypatch, tenant, limit=10, recorder=recorder
    )
    assert resp.status_code == 200, resp.text
    assert recorder.kinds == ["readiness", "exact_rank"], recorder.kinds


# ---------------------------------------------------------------------------
# B. the rollout rule: never a mixture
# ---------------------------------------------------------------------------


async def test_a_partially_converted_tenant_is_served_by_the_legacy_path(
    monkeypatch, seeded, sync_session, async_client_factory
):
    """One unconverted row sends the *whole* tenant back to the legacy path.

    The row without a typed vector is invisible to the SQL path.  If the
    exact path were used for the converted rows alone, the answer would
    be a mixture -- and the unconverted row would silently disappear.
    """
    tenant = seeded["tenants"]["partial"]
    recorder = _Recorder()
    resp = await async_client_factory(
        monkeypatch, tenant, limit=10, recorder=recorder
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # The legacy path served the result: the unconverted row is in it.
    ids = {r["alert_id"] for r in body["results"]}
    assert str(seeded["alerts"]["partial_typed"]) in ids
    assert str(seeded["alerts"]["partial_untyped"]) in ids

    assert "exact_rank" not in recorder.kinds, recorder.kinds
    assert recorder.kinds[0] == "readiness"
    assert "legacy_embeddings" in recorder.kinds


async def test_the_rollout_rule_is_tenant_scoped(
    monkeypatch, seeded, async_client_factory
):
    """The unconverted row of *another* tenant does not slow this one down.

    The readiness check is tenant-scoped: a tenant that is fully
    converted is served by the exact SQL path even while a neighbour is
    still being backfilled.
    """
    tenant = seeded["tenants"]["full"]
    recorder = _Recorder()
    resp = await async_client_factory(
        monkeypatch, tenant, limit=10, recorder=recorder
    )
    assert resp.status_code == 200, resp.text
    assert "exact_rank" in recorder.kinds, recorder.kinds


# ---------------------------------------------------------------------------
# C. the tenant fence
# ---------------------------------------------------------------------------


async def test_a_cross_tenant_row_neither_leaks_nor_takes_a_slot(
    monkeypatch, seeded, async_client_factory
):
    """An embedding of an alert of another tenant is not a result.

    The legacy path filtered the alert *after* the ranking, so such a row
    consumed one of the K slots.  The exact path joins the alerts before
    the limit, so it does not.
    """
    tenant = seeded["tenants"]["mismatch"]
    resp = await async_client_factory(monkeypatch, tenant, limit=1)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert len(body["results"]) == 1
    assert body["results"][0]["alert_id"] == str(seeded["alerts"]["mismatch_alert"])
    assert body["results"][0]["title"] == "mismatch good"
    # The alert of the other tenant is not even hinted at.
    assert "foreign alert" not in resp.text


async def test_the_exact_path_never_returns_another_tenants_alert(
    monkeypatch, seeded, async_client_factory
):
    tenant = seeded["tenants"]["full"]
    resp = await async_client_factory(monkeypatch, tenant, limit=50)
    assert resp.status_code == 200, resp.text
    ids = {r["alert_id"] for r in resp.json()["results"]}
    assert str(seeded["alerts"]["foreign_alert"]) not in ids


# ---------------------------------------------------------------------------
# D. the zero-vector semantics
# ---------------------------------------------------------------------------


async def test_a_zero_vector_scores_zero_and_ranks_above_a_negative_score(
    monkeypatch, seeded, async_client_factory
):
    """The zero-norm vector keeps the score 0.0 of the legacy path.

    pgvector answers ``NaN`` for the cosine distance of a zero-norm
    vector, and PostgreSQL sorts ``NaN`` after every real number -- the
    zero vector would end up *below* the negative scores.  The exact path
    maps it to the distance of a score of 0.0, exactly like the legacy
    path.
    """
    tenant = seeded["tenants"]["full"]
    resp = await async_client_factory(monkeypatch, tenant, limit=50)
    assert resp.status_code == 200, resp.text
    results = {r["alert_id"]: r for r in resp.json()["results"]}

    zero = results[str(seeded["alerts"]["full_zero"])]
    negative = results[str(seeded["alerts"]["full_negative"])]
    assert zero["score"] == 0.0
    assert negative["score"] < 0.0
    # The zero vector ranks above the negative score.
    order = [r["alert_id"] for r in resp.json()["results"]]
    assert order.index(str(seeded["alerts"]["full_zero"])) < order.index(
        str(seeded["alerts"]["full_negative"])
    )


async def test_a_zero_query_vector_scores_every_row_zero(
    monkeypatch, seeded, async_client_factory
):
    """A zero query vector has no direction: every row scores 0.0."""
    tenant = seeded["tenants"]["full"]
    resp = await async_client_factory(
        monkeypatch, tenant, limit=50, vector=[0.0, 0.0, 0.0]
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["results"]
    assert all(r["score"] == 0.0 for r in body["results"])
    # Equal scores: the order is the alert id, ascending.
    ids = [r["alert_id"] for r in body["results"]]
    assert ids == sorted(ids)


# ---------------------------------------------------------------------------
# E. the ties
# ---------------------------------------------------------------------------


async def test_equal_distances_are_ordered_by_the_alert_id(
    monkeypatch, seeded, async_client_factory
):
    """Two rows of the same distance keep a deterministic order."""
    tenant = seeded["tenants"]["full"]
    resp = await async_client_factory(monkeypatch, tenant, limit=50)
    assert resp.status_code == 200, resp.text
    results = resp.json()["results"]

    smaller, larger = sorted(
        [str(seeded["alerts"]["full_tie_a"]), str(seeded["alerts"]["full_tie_b"])]
    )
    index_smaller = next(i for i, r in enumerate(results) if r["alert_id"] == smaller)
    index_larger = next(i for i, r in enumerate(results) if r["alert_id"] == larger)

    # The two rows have the very same distance.
    assert results[index_smaller]["score"] == results[index_larger]["score"]

    # The tie-break is the alert id, ascending: the row with the
    # *smaller* id comes first.  The two rows were inserted in the
    # opposite order of their ids, so an implementation that ordered
    # only by the distance would return them in the insertion order
    # and this assertion would fail.
    assert index_smaller < index_larger


# ---------------------------------------------------------------------------
# F. the profile and dimension rules
# ---------------------------------------------------------------------------


async def test_a_tenant_of_another_vector_space_is_not_ready(
    monkeypatch, seeded, async_client_factory
):
    """Embeddings of another model are not "no match", they are "not ready"."""
    tenant = seeded["tenants"]["other"]
    resp = await async_client_factory(monkeypatch, tenant, limit=10)
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["results"] == []
    assert body["status"] == "index_not_ready"


async def test_a_tenant_without_any_embedding_has_no_match(
    monkeypatch, seeded, async_client_factory
):
    tenant = seeded["tenants"]["empty"]
    resp = await async_client_factory(monkeypatch, tenant, limit=10)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["results"] == []
    assert body["status"] == "no_matches"


async def test_a_stored_vector_of_another_dimension_is_not_scored(
    sync_session, seeded
):
    """A row of the current profile but of another dimension is not scored.

    pgvector refuses to compare vectors of different dimensions, so the
    dimension is checked in SQL -- and a row of the wrong dimension is
    not a low score, it is no score at all.
    """
    from app.db.models.alert_embedding import AlertEmbedding
    from app.db.models.normalized_alert import NormalizedAlert
    from app.vector.exact import (
        build_exact_rank_statement,
        build_readiness_statement,
        rows_to_hits,
        rows_to_readiness,
    )

    profile = _profile()
    tenant = seeded["tenants"]["full"]
    alert_id = uuid4()
    sync_session.add(
        NormalizedAlert(
            id=alert_id,
            tenant_id=tenant,
            fingerprint=f"fp-{alert_id.hex}",
            time_bucket="stageb",
            source="firewall",
            title="wrong dimension",
            severity="medium",
            status="NORMALIZED",
            detected_at=datetime.now(UTC),
            normalized_payload={},
            lifecycle_state="new",
            tags=[],
        )
    )
    sync_session.flush()
    sync_session.add(
        AlertEmbedding(
            id=uuid4(),
            tenant_id=tenant,
            alert_id=alert_id,
            model_name=profile.profile_id,
            vector=[1.0, 0.0],  # two dimensions, not three
            embedding_v=[1.0, 0.0],
        )
    )
    sync_session.commit()
    try:
        readiness = rows_to_readiness(
            sync_session.execute(
                build_readiness_statement(tenant, profile.profile_id)
            ).one()
        )
        assert readiness.profile_typed_null_rows == 0
        # The statement does not fail, and the row of the wrong dimension
        # is not among the results.
        hits = rows_to_hits(
            sync_session.execute(
                build_exact_rank_statement(
                    tenant, profile.profile_id, QUERY, DIM, 50
                )
            ).all()
        )
        assert alert_id not in {hit.alert_id for hit in hits}
    finally:
        sync_session.rollback()


async def test_a_tenant_whose_rows_have_another_dimension_is_not_ready(
    monkeypatch, sync_session, seeded, async_client_factory
):
    """A tenant whose current-profile rows all have another dimension.

    The readiness aggregate counts the rows of the profile, so such a
    tenant *is* fully converted -- the rows carry a typed vector.  But
    none of them can be compared with the query vector, so the tenant
    holds no comparable vector: the answer is ``index_not_ready``, not
    ``no_matches`` and not a score of ``0.0``.

    The legacy path answers the same way, and this test pins the two
    paths to the same answer.
    """
    from app.db.models.alert_embedding import AlertEmbedding
    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.tenant import Tenant

    profile = _profile()
    tenant = uuid4()
    sync_session.add(Tenant(id=tenant, name=f"stageb-dim-{tenant.hex[:8]}"))
    sync_session.flush()
    alert_id = uuid4()
    sync_session.add(
        NormalizedAlert(
            id=alert_id,
            tenant_id=tenant,
            fingerprint=f"fp-{alert_id.hex}",
            time_bucket="stageb",
            source="firewall",
            title="other dimension",
            severity="medium",
            status="NORMALIZED",
            detected_at=datetime.now(UTC),
            normalized_payload={},
            lifecycle_state="new",
            tags=[],
        )
    )
    sync_session.flush()
    sync_session.add(
        AlertEmbedding(
            id=uuid4(),
            tenant_id=tenant,
            alert_id=alert_id,
            model_name=profile.profile_id,
            vector=[1.0, 0.0, 0.0, 0.0],  # four dimensions, not three
            embedding_v=[1.0, 0.0, 0.0, 0.0],
        )
    )
    sync_session.commit()
    try:
        resp = await async_client_factory(monkeypatch, tenant, limit=10)
        assert resp.status_code == 409, resp.text
        body = resp.json()
        assert body["results"] == []
        assert body["status"] == "index_not_ready"
    finally:
        sync_session.rollback()


async def test_a_query_vector_that_contradicts_its_profile_is_refused(
    monkeypatch, seeded, async_client_factory
):
    """A vector of the wrong length is a contract failure, not a score."""
    from app.services.embedding import EmbeddingResult, EmbeddingVector

    tenant = seeded["tenants"]["full"]
    profile = _profile()
    recorder = _Recorder()

    def _bad_query(text):
        # A vector of two dimensions under a profile that declares three.
        return EmbeddingResult(
            vector=EmbeddingVector([1.0, 0.0], profile), profile=profile, purpose="query"
        )

    resp = await async_client_factory(
        monkeypatch, tenant, limit=10, recorder=recorder, embed=_bad_query
    )
    assert resp.status_code == 503, resp.text
    body = resp.json()
    assert body["results"] == []
    assert body["status"] == "embedding_unavailable"
    # The refusal happens before the first database statement.
    assert recorder.statements == []


# ---------------------------------------------------------------------------
# G. the limit
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("limit", [1, 5, 10, 50])
async def test_the_limit_is_the_number_of_returned_rows(
    monkeypatch, seeded, async_client_factory, limit
):
    tenant = seeded["tenants"]["many"]
    resp = await async_client_factory(monkeypatch, tenant, limit=limit)
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["results"]) == limit


async def test_the_limit_is_applied_by_the_database(
    monkeypatch, seeded, async_client_factory
):
    """The K rows are chosen by the SQL, not by the process."""
    tenant = seeded["tenants"]["many"]
    recorder = _Recorder()
    resp = await async_client_factory(
        monkeypatch, tenant, limit=3, recorder=recorder
    )
    assert resp.status_code == 200, resp.text
    rank_statements = [
        s for s in recorder.statements if "<=>" in s
    ]
    assert len(rank_statements) == 1
    assert "LIMIT" in rank_statements[0].upper()


# ---------------------------------------------------------------------------
# H. the vectors are bound as vectors, so that the database parses them
#    once per execution and not once per row
# ---------------------------------------------------------------------------


def test_the_vector_parameters_are_bound_as_vectors():
    """The statement declares the vector parameters with the vector type.

    This is the guard against the generic-plan regression that the
    independent review of 2026-12-09 found and that this change fixes.

    The vector used to travel as a *text* parameter that the statement
    cast to ``vector`` (``CAST($1::VARCHAR AS VECTOR)``).  With the
    **custom** plan the cast is folded into a constant at planning
    time.  With the **generic** plan -- the plan a prepared statement
    caches after a handful of executions, which is what a long-lived
    pooled connection uses -- the parameter is unknown at planning
    time, the cast is no longer constant, and PostgreSQL parses the
    text of the vector again **for every row of the tenant**.  At 9 000
    rows that is 9 000 parses of a 768-dimension vector, and the
    statement goes from 88 ms to 943 ms.

    Binding the parameters with the type ``vector`` moves the parse to
    the moment the parameter is bound, which happens once per
    execution.  The assertion below is on the *rendered statement*, so
    it does not depend on a timing, and it cannot be satisfied by a
    statement that casts a text parameter.
    """
    from sqlalchemy.dialects.postgresql import asyncpg as asyncpg_dialect

    from app.vector.exact import build_exact_rank_statement

    statement = build_exact_rank_statement(
        uuid4(), _profile().profile_id, QUERY, DIM, 10
    )
    rendered = str(statement.compile(dialect=asyncpg_dialect.dialect()))

    # The vector parameters are cast to VECTOR, and they are not cast
    # from VARCHAR: the cast of a text parameter is the defect.
    assert "::VARCHAR AS VECTOR" not in rendered, rendered
    assert "AS VECTOR)" in rendered, rendered

    # The values themselves are still the vectors -- the change is the
    # declared type, not the value.
    compiled = statement.compile(dialect=asyncpg_dialect.dialect())
    vectors = [v for k, v in compiled.params.items() if isinstance(v, list)]
    assert len(vectors) == 2, compiled.params.keys()
    assert vectors[0] == [0.0] * DIM, vectors[0]
    assert vectors[1] == list(QUERY), vectors[1]


def test_the_vector_travels_as_the_very_same_text_as_before():
    """The correction changed the *declared type* of the parameter, not the value.

    The statement used to build the text of the vector itself
    (``"[" + ",".join(repr(float(v)) for v in vector) + "]"``) and to
    bind it as a text parameter.  It now hands the list of floats to
    pgvector's own ``Vector`` type, whose bind processor writes **the
    same text** for the query vector -- byte for byte.  Only the
    declared type of the parameter changed, and that is what moved the
    parse from once per row to once per execution.

    The **zero** vector is the one case where the text is not literally
    the same: the old code wrote ``[0,0,0,0,0]`` and pgvector writes
    ``[0.0,0.0,0.0,0.0,0.0]``.  The two are different strings and the
    very same vector, so the test asserts the *equality of the parsed
    vectors* in the database, and not the equality of the strings.
    """
    from pgvector.vector import Vector as PgVector
    from sqlalchemy.dialects.postgresql import asyncpg as asyncpg_dialect

    from app.vector.exact import build_exact_rank_statement

    vector = [0.1, 1 / 3, -0.0, 1e-8, 0.5]
    # The old formatter of the query vector, verbatim.
    expected = "[" + ",".join(repr(float(v)) for v in vector) + "]"
    assert PgVector._to_db([float(v) for v in vector]) == expected

    statement = build_exact_rank_statement(
        uuid4(), _profile().profile_id, vector, len(vector), 10
    )
    compiled = statement.compile(dialect=asyncpg_dialect.dialect())
    bound = [value for value in compiled.params.values() if isinstance(value, list)]
    assert len(bound) == 2, bound

    texts = {PgVector._to_db(value) for value in bound}
    # The query vector travels as the very same text as before.
    assert expected in texts, texts
    # The zero vector travels as pgvector's own text.
    zero_text = PgVector._to_db([0.0] * len(vector))
    assert zero_text in texts, texts
    assert zero_text == "[" + ",".join(["0.0"] * len(vector)) + "]"
    # ... and that is the very same vector as the old "[0,0,0,0,0]".
    assert zero_text != "[" + ",".join(["0"] * len(vector)) + "]"


async def test_the_zero_vector_is_the_same_vector_as_the_one_of_before(seeded):
    """The zero vector the statement binds is *equal* to the one of before.

    The text of the zero vector changed (``[0,0,0,0,0]`` became
    ``[0.0,0.0,0.0,0.0,0.0]``); the vector did not.  This test asks
    the **database** -- the parser of ``vector_in`` is the one that
    decides -- whether the two texts are the same vector.
    """
    from pgvector.vector import Vector as PgVector
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.vector.exact import build_exact_rank_statement

    dimensions = 5
    old_text = "[" + ",".join(["0"] * dimensions) + "]"
    new_text = "[" + ",".join(["0.0"] * dimensions) + "]"

    engine = create_async_engine(os.environ["TEST_DATABASE_URL_ASYNC"])
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with SessionLocal() as session:
            equal = await session.execute(
                text("SELECT CAST(:old AS VECTOR) = CAST(:new AS VECTOR)"),
                {"old": old_text, "new": new_text},
            )
            assert equal.scalar() is True
            # ... and the same for the vector of the statement itself.
            statement = build_exact_rank_statement(
                seeded["tenants"]["many"],
                _profile().profile_id,
                [0.25] * dimensions,
                dimensions,
                10,
            )
            compiled = statement.compile()
            bound = [
                value for value in compiled.params.values() if isinstance(value, list)
            ]
            assert len(bound) == 2, bound

            zero = [value for value in bound if set(value) == {0.0}]
            assert len(zero) == 1, bound
            same = await session.execute(
                text("SELECT CAST(:old AS VECTOR) = CAST(:new AS VECTOR)"),
                {"old": old_text, "new": PgVector._to_db(zero[0])},
            )
            assert same.scalar() is True
    finally:
        await engine.dispose()


async def test_the_prepared_statement_binds_the_vectors_as_vectors(
    monkeypatch, seeded, async_client_factory
):
    """The database sees the vector parameters as vectors.

    The proof is read from the catalogue of the server itself:
    ``pg_prepared_statements.parameter_types`` holds the type of every
    parameter of the prepared statement, and the type of the two vector
    parameters has to be the ``vector`` type.  A statement that casts
    a text parameter would show ``varchar`` there instead -- and that
    is exactly the defect the guard above is about.

    The row that is inspected is the one with the **most** parameters.
    The query above matches its own text -- the pattern ``vector_dims``
    appears in it -- and that self-match has no parameter at all, so
    the order has to be decided by something else than the order of the
    rows.
    """
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.vector.exact import build_exact_rank_statement

    tenant = seeded["tenants"]["many"]
    resp = await async_client_factory(monkeypatch, tenant, limit=3)
    assert resp.status_code == 200, resp.text

    engine = create_async_engine(os.environ["TEST_DATABASE_URL_ASYNC"])
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with SessionLocal() as session:
            statement = build_exact_rank_statement(
                tenant, _profile().profile_id, QUERY, DIM, 10
            )
            await session.execute(statement)
            rows = (
                await session.execute(
                    text(
                        "SELECT parameter_types FROM pg_prepared_statements "
                        "WHERE statement LIKE '%vector_dims%' "
                        "ORDER BY coalesce(array_length(parameter_types, 1), 0) DESC"
                    )
                )
            ).all()
    finally:
        await engine.dispose()

    assert rows, "the ranking statement was not prepared on the connection"
    # ``parameter_types`` is an array of type names.
    parameter_types = [str(name) for name in rows[0][0]]

    # The two vector parameters -- the zero vector and the query vector
    # -- are vectors.  The statement holds no other vector parameter.
    assert parameter_types.count("vector") == 2, parameter_types
    # The only textual parameter is the profile name, so the vector
    # values do not travel as text any more.
    assert parameter_types.count("character varying") == 1, parameter_types


# ---------------------------------------------------------------------------
# H. no N+1
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("limit", [1, 5, 50])
async def test_the_exact_path_issues_a_constant_number_of_statements(
    monkeypatch, seeded, async_client_factory, limit
):
    """The statement count does not grow with the number of results.

    This is the no-N+1 proof: the metadata of the alerts travels with
    the ranking, so there is no second statement per result.

    The count of **two** is the count of the ordinary **result-bearing**
    path: the readiness aggregate and the ranking.  It is *not* the
    count of every possible outcome of the exact path -- the
    empty-ranking branch asks one more question, and the next test
    pins that.
    """
    tenant = seeded["tenants"]["many"]
    recorder = _Recorder()
    resp = await async_client_factory(
        monkeypatch, tenant, limit=limit, recorder=recorder
    )
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["results"]) == limit
    assert recorder.kinds == ["readiness", "exact_rank"], recorder.kinds


async def test_the_empty_ranking_branch_asks_one_more_question(
    monkeypatch, seeded, async_client_factory, sync_session
):
    """The two-statement claim is about the **result-bearing** path.

    When the ranking returns no row, the exact path cannot tell
    "the tenant holds no comparable vector at all" from "the tenant
    holds comparable vectors, but none of their alerts matched".
    The two are different answers (``index_not_ready`` and
    ``no_matches``), so the branch asks one more question -- and that
    question needs its own statement.

    The branch changes **no** response semantics: it does not invent a
    score, and it does not change the status of the result-bearing
    path.
    """
    from app.db.models.alert_embedding import AlertEmbedding
    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.tenant import Tenant

    profile = _profile()
    # A tenant of its own, so that the shared fixture is not disturbed.
    tenant = uuid4()
    sync_session.add(Tenant(id=tenant, name=f"stageb-orphan-{tenant.hex[:8]}"))
    # An alert of *another* tenant, with no embedding of its own.
    foreign_alert = uuid4()
    sync_session.add(
        NormalizedAlert(
            id=foreign_alert,
            tenant_id=seeded["tenants"]["full"],
            fingerprint=f"fp-{foreign_alert.hex}",
            time_bucket="stageb",
            source="firewall",
            title="orphan foreign alert",
            severity="medium",
            status="NORMALIZED",
            detected_at=datetime.now(UTC),
            normalized_payload={},
            lifecycle_state="new",
            tags=[],
        )
    )
    sync_session.flush()
    # One row of the current profile, fully converted -- so that the
    # readiness aggregate sends the tenant to the exact path -- but
    # pointing at the alert of *another* tenant, so that the join of
    # the ranking finds nothing.
    sync_session.add(
        AlertEmbedding(
            id=uuid4(),
            tenant_id=tenant,
            alert_id=foreign_alert,
            model_name=profile.profile_id,
            vector=list(QUERY),
            embedding_v=list(QUERY),
        )
    )
    sync_session.commit()

    recorder = _Recorder()
    resp = await async_client_factory(monkeypatch, tenant, limit=10, recorder=recorder)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["results"] == []
    assert body["status"] == "no_matches"

    # Three statements: the readiness aggregate, the ranking, and the
    # compatibility check of the empty-ranking branch.
    assert recorder.kinds == [
        "readiness",
        "exact_rank",
        "compatibility_check",
    ], recorder.kinds
    # The third statement is the compatibility check, and it asks the
    # question of the compatibility.
    assert "vector_dims" in recorder.statements[2], recorder.statements[2]


async def test_the_exact_path_does_not_read_the_vector_column_into_python(
    monkeypatch, seeded, async_client_factory
):
    """The typed vector never travels to the process.

    Only the alert id, the score and the title come back -- the vector
    itself stays in the database.
    """
    tenant = seeded["tenants"]["many"]
    recorder = _Recorder()
    resp = await async_client_factory(
        monkeypatch, tenant, limit=50, recorder=recorder
    )
    assert resp.status_code == 200, resp.text
    for statement in recorder.statements:
        if "<=>" in statement:
            # The query vector travels as the bound parameter of the
            # statement; the stored vectors are never selected.
            assert "embedding_v" in statement
            assert "SELECT alert_embeddings.embedding_v" not in statement


# ---------------------------------------------------------------------------
# I. the synchronous caller
# ---------------------------------------------------------------------------


def test_the_synchronous_store_uses_the_same_exact_ranking(
    sync_session, seeded
):
    """``VectorStore.semantic_search`` ranks in the database as well."""
    from app.vector.store import VectorStore

    tenant = seeded["tenants"]["full"]
    hits = VectorStore().semantic_search(
        sync_session,
        tenant_id=tenant,
        query_vector=list(QUERY),
        limit=50,
        profile=_profile(),
    )
    legacy = _legacy_scores(sync_session, tenant)
    assert [str(alert_id) for alert_id, _ in hits] == [
        str(alert_id) for alert_id, _ in legacy
    ]


def test_the_synchronous_store_falls_back_for_an_unconverted_tenant(
    sync_session, seeded
):
    from app.vector.store import VectorStore

    tenant = seeded["tenants"]["partial"]
    hits = VectorStore().semantic_search(
        sync_session,
        tenant_id=tenant,
        query_vector=list(QUERY),
        limit=50,
        profile=_profile(),
    )
    ids = {str(alert_id) for alert_id, _ in hits}
    # The unconverted row is part of the answer -- the fallback serves
    # the complete result.
    assert str(seeded["alerts"]["partial_untyped"]) in ids
