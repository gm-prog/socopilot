"""Re-index strategy tests (M4.2.1) -- database backed.

The re-index is the operational answer to an embedding-profile change:
the stored vectors of a tenant belong to the old vector space, and the
search endpoint refuses to score them (``409 index_not_ready``) until the
alerts are embedded again.

These tests require a disposable PostgreSQL with the schema migrated
(``TEST_DATABASE_URL``).  Without it the module is skipped -- a skipped
test is never reported as a pass.  The gate harness runs this module in
its own step, like the CI job does for the other DB-backed suites.

The provider is replaced by an injected embedding function: no model is
contacted, so the tests prove the *strategy* (tenant scoping, idempotence,
resumability, the preserved previous vector), not the model quality.
"""

import os
import sys
from datetime import UTC, datetime
from uuid import uuid4

import pytest

os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="requires TEST_DATABASE_URL (disposable PostgreSQL with migrations applied)",
    ),
]


@pytest.fixture(scope="module")
def sync_session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as session:
        yield session
    engine.dispose()


@pytest.fixture
def tenant_pair(sync_session):
    """Two tenants with two alerts each and one stored embedding each."""
    from app.db.models.alert_embedding import AlertEmbedding
    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.tenant import Tenant

    ta, tb = uuid4(), uuid4()
    now = datetime.now(UTC)
    sync_session.add(Tenant(id=ta, name=f"reindex-a-{ta.hex[:8]}"))
    sync_session.add(Tenant(id=tb, name=f"reindex-b-{tb.hex[:8]}"))
    sync_session.flush()

    alerts = []
    for tenant in (ta, tb):
        for index in range(2):
            alert = NormalizedAlert(
                id=uuid4(),
                tenant_id=tenant,
                fingerprint=f"fp-{uuid4().hex[:8]}",
                time_bucket="2026-12-01T10:00:00Z",
                source="siem",
                title=f"Alert {index} of tenant {tenant.hex[:6]}",
                description="suspicious powershell execution",
                severity="high",
                status="NORMALIZED",
                detected_at=now,
                normalized_payload={},
                lifecycle_state="new",
                tags=[],
            )
            sync_session.add(alert)
            sync_session.flush()
            # A stored vector of the *old* profile.
            sync_session.add(
                AlertEmbedding(
                    id=uuid4(),
                    tenant_id=tenant,
                    alert_id=alert.id,
                    model_name="legacy-profile:all-MiniLM-L6-v2:384:none:8000",
                    vector=[0.1, 0.2, 0.3],
                    text_source=None,
                )
            )
            alerts.append(alert)
    sync_session.commit()
    yield ta, tb, alerts
    for alert in alerts:
        sync_session.query(AlertEmbedding).filter(
            AlertEmbedding.alert_id == alert.id
        ).delete()
    for alert in alerts:
        sync_session.delete(alert)
    sync_session.query(Tenant).filter(Tenant.id.in_([ta, tb])).delete()
    sync_session.commit()


def _profile(model: str = "nomic-embed-text:v1.5", dimensions: int = 3):
    from app.services.embedding import resolve_profile

    return resolve_profile(model, dimensions)


def _embedding_stub(vector, profile=None, *, result_profile=None, vector_profile=None):
    """An embedding function that returns a fixed vector.

    The result models the real one: the vector carries the profile that
    configured the request, so the stored row names the vector space it
    belongs to.

    ``result_profile`` and ``vector_profile`` make the two identities of
    the answer independent, so a test can produce an answer whose result
    and vector disagree -- the case the re-index has to refuse.
    """
    from app.services.embedding import EmbeddingResult, EmbeddingVector

    def _embed(text):
        named = profile if result_profile is None else result_profile
        carried = profile if vector_profile is None else vector_profile
        return EmbeddingResult(
            vector=EmbeddingVector(list(vector), carried),
            profile=named,
            purpose="document",
        )

    return _embed


def test_the_plan_selects_the_alerts_of_another_profile(sync_session, tenant_pair):
    from app.services.reindex import plan_reindex

    ta, tb, alerts = tenant_pair
    profile = _profile()

    targets = plan_reindex(sync_session, profile=profile, batch_size=100)

    # Every alert of the fixture is selected: its stored vector belongs to
    # another profile.  The plan is not restricted to the alerts of this
    # fixture -- other tenants of the database may exist -- but the
    # fixture's alerts are all in it.
    selected = {t.alert_id for t in targets}
    assert {alert.id for alert in alerts} <= selected
    assert {ta, tb} <= {t.tenant_id for t in targets}

    # Tenant-scoped, the plan is exactly the alerts of that tenant.
    own = plan_reindex(sync_session, profile=profile, tenant_id=ta, batch_size=100)
    assert len(own) == 2
    assert {t.tenant_id for t in own} == {ta}


def test_the_plan_is_tenant_scoped(sync_session, tenant_pair):
    from app.services.reindex import plan_reindex

    ta, tb, _ = tenant_pair
    profile = _profile()

    targets = plan_reindex(sync_session, profile=profile, tenant_id=ta, batch_size=100)

    assert len(targets) == 2
    assert {t.tenant_id for t in targets} == {ta}


def test_the_run_is_idempotent_and_replaces_the_stored_vector(sync_session, tenant_pair):
    from app.db.models.alert_embedding import AlertEmbedding
    from app.services.reindex import plan_reindex, reindex_batch

    ta, tb, alerts = tenant_pair
    profile = _profile()

    targets = plan_reindex(sync_session, profile=profile, tenant_id=ta, batch_size=100)
    report = reindex_batch(
        sync_session, targets, profile=profile, embed=_embedding_stub([1.0, 0.0, 0.0], profile)
    )
    assert report.embedded == 2
    assert report.failed == 0

    rows = (
        sync_session.query(AlertEmbedding)
        .filter(AlertEmbedding.tenant_id == ta)
        .all()
    )
    assert len(rows) == 2, "the run must not create a second row per alert"
    for row in rows:
        assert row.model_name == profile.profile_id
        assert list(row.vector) == [1.0, 0.0, 0.0]

    # The plan is empty now: a second run has nothing to do.
    again = plan_reindex(sync_session, profile=profile, tenant_id=ta, batch_size=100)
    assert again == []

    # Running the second time changes nothing.
    report = reindex_batch(
        sync_session, again, profile=profile, embed=_embedding_stub([0.0, 1.0, 0.0], profile)
    )
    assert report.planned == 0
    assert report.embedded == 0


def test_the_run_never_touches_another_tenant(sync_session, tenant_pair):
    from app.db.models.alert_embedding import AlertEmbedding
    from app.services.reindex import plan_reindex, reindex_batch

    ta, tb, _ = tenant_pair
    profile = _profile()

    targets = plan_reindex(sync_session, profile=profile, tenant_id=ta, batch_size=100)
    reindex_batch(
        sync_session, targets, profile=profile, embed=_embedding_stub([1.0, 0.0, 0.0], profile)
    )

    other = (
        sync_session.query(AlertEmbedding)
        .filter(AlertEmbedding.tenant_id == tb)
        .all()
    )
    assert len(other) == 2
    for row in other:
        assert row.model_name == "legacy-profile:all-MiniLM-L6-v2:384:none:8000"
        assert list(row.vector) == [0.1, 0.2, 0.3]


def test_a_failing_provider_keeps_the_previous_vector(sync_session, tenant_pair):
    from app.db.models.alert_embedding import AlertEmbedding
    from app.services.embedding import EmbeddingUnavailableError
    from app.services.reindex import plan_reindex, reindex_batch

    ta, tb, _ = tenant_pair
    profile = _profile()

    def _broken(text):
        raise EmbeddingUnavailableError("the provider is unreachable")

    targets = plan_reindex(sync_session, profile=profile, tenant_id=ta, batch_size=100)
    report = reindex_batch(sync_session, targets, profile=profile, embed=_broken)

    assert report.failed == 2
    assert report.embedded == 0

    rows = (
        sync_session.query(AlertEmbedding)
        .filter(AlertEmbedding.tenant_id == ta)
        .all()
    )
    for row in rows:
        # The previous vector is still there: a failed re-index destroys
        # nothing, and the next run retries the alert.
        assert row.model_name == "legacy-profile:all-MiniLM-L6-v2:384:none:8000"
        assert list(row.vector) == [0.1, 0.2, 0.3]


def test_a_result_without_a_profile_is_not_written(sync_session, tenant_pair):
    """An answer that names no vector space is a failed alert.

    The result of the embedding has to name the space it belongs to.
    Without that name there is nothing to compare with the profile the
    run writes, and the previous vector of the alert stays untouched.
    """
    from app.db.models.alert_embedding import AlertEmbedding
    from app.services.reindex import plan_reindex, reindex_batch

    ta, _tb, _alerts = tenant_pair
    profile = _profile()

    targets = plan_reindex(sync_session, profile=profile, tenant_id=ta, batch_size=100)
    report = reindex_batch(
        sync_session, targets, profile=profile, embed=_embedding_stub([1.0, 0.0, 0.0])
    )

    assert report.planned == 2
    assert report.embedded == 0
    assert report.failed == 2

    rows = (
        sync_session.query(AlertEmbedding)
        .filter(AlertEmbedding.tenant_id == ta)
        .all()
    )
    for row in rows:
        assert row.model_name == "legacy-profile:all-MiniLM-L6-v2:384:none:8000"
        assert list(row.vector) == [0.1, 0.2, 0.3]


def test_a_result_of_another_profile_is_not_written(sync_session, tenant_pair):
    """An answer of another vector space is a failed alert.

    The run writes the active profile.  An answer that belongs to another
    space must not be published under the active one -- not even when
    the two spaces have the same number of dimensions.
    """
    from app.db.models.alert_embedding import AlertEmbedding
    from app.services.reindex import plan_reindex, reindex_batch

    ta, _tb, _alerts = tenant_pair
    profile = _profile()
    other = _profile("custom-e5", 3)
    assert other.profile_id != profile.profile_id
    assert other.dimensions == profile.dimensions

    targets = plan_reindex(sync_session, profile=profile, tenant_id=ta, batch_size=100)
    report = reindex_batch(
        sync_session,
        targets,
        profile=profile,
        embed=_embedding_stub([1.0, 0.0, 0.0], result_profile=other, vector_profile=other),
    )

    assert report.embedded == 0
    assert report.failed == 2

    rows = (
        sync_session.query(AlertEmbedding)
        .filter(AlertEmbedding.tenant_id == ta)
        .all()
    )
    for row in rows:
        assert row.model_name == "legacy-profile:all-MiniLM-L6-v2:384:none:8000"
        assert list(row.vector) == [0.1, 0.2, 0.3]


def test_a_vector_of_another_profile_is_not_written(sync_session, tenant_pair):
    """A result and a vector that disagree are a failed alert.

    The result names the active profile, but the vector itself belongs
    to another space.  The vector is what is stored, so the run has to
    look at the vector -- not only at the label of the result.
    """
    from app.db.models.alert_embedding import AlertEmbedding
    from app.services.reindex import plan_reindex, reindex_batch

    ta, _tb, _alerts = tenant_pair
    profile = _profile()
    other = _profile("custom-e5", 3)

    targets = plan_reindex(sync_session, profile=profile, tenant_id=ta, batch_size=100)
    report = reindex_batch(
        sync_session,
        targets,
        profile=profile,
        embed=_embedding_stub([1.0, 0.0, 0.0], result_profile=profile, vector_profile=other),
    )

    assert report.embedded == 0
    assert report.failed == 2

    rows = (
        sync_session.query(AlertEmbedding)
        .filter(AlertEmbedding.tenant_id == ta)
        .all()
    )
    for row in rows:
        assert row.model_name == "legacy-profile:all-MiniLM-L6-v2:384:none:8000"
        assert list(row.vector) == [0.1, 0.2, 0.3]


def test_the_estimate_matches_the_plan(sync_session, tenant_pair):
    from app.services.reindex import count_reindex_targets, plan_reindex

    ta, tb, _ = tenant_pair
    profile = _profile()

    estimate = count_reindex_targets(sync_session, profile=profile, tenant_id=ta)
    targets = plan_reindex(sync_session, profile=profile, tenant_id=ta, batch_size=100)
    assert estimate == len(targets) == 2


def test_the_estimate_is_a_database_count(sync_session, tenant_pair):
    """The dry-run estimate must not load the alert population.

    The estimate is a ``COUNT(*)`` in the database; it must not select
    and materialize every matching alert id in the memory of the process.
    The predicates are the ones of the plan, so the estimate can never
    describe a different set of alerts than the run.
    """
    from app.services.reindex import (
        _reindex_count_statement,
        _reindex_plan_statement,
        count_reindex_targets,
        plan_reindex,
    )

    ta, tb, _ = tenant_pair
    profile = _profile()

    count_stmt = _reindex_count_statement(profile, tenant_id=ta)
    plan_stmt = _reindex_plan_statement(profile, tenant_id=ta)
    count_sql = str(count_stmt.compile(compile_kwargs={"literal_binds": True}))
    plan_sql = str(plan_stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "count(*)" in count_sql.lower()
    # The count statement selects no alert column at all (the id appears
    # only in the join condition of the embedding table).
    assert "select normalized_alerts.id" not in count_sql.lower()
    assert "select count(*)" in " ".join(count_sql.lower().split())
    # The tenant predicate and the stale-profile predicate are the ones of
    # the plan.
    assert "tenant_id" in count_sql
    assert "model_name" in count_sql
    assert "model_name" in plan_sql

    estimate = count_reindex_targets(sync_session, profile=profile, tenant_id=ta)
    targets = plan_reindex(sync_session, profile=profile, tenant_id=ta, batch_size=100)
    assert estimate == len(targets)
