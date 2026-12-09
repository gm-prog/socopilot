"""Typed vector storage and safe backfill (M4.2.2.2) -- database backed.

These tests require a disposable PostgreSQL with the schema migrated
(``TEST_DATABASE_URL``).  Without it the module is skipped -- a skipped
test is never reported as a pass.

What is proved here:

* the typed column is additive, nullable and dimension-unconstrained, and
  the JSONB column keeps its semantics;
* ``VectorStore.upsert()`` writes both representations in one statement
  and rolls the whole upsert back when the typed write fails;
* the dedicated backfill converts the rows whose typed column is NULL,
  records every malformed row with a reason, survives an interruption,
  is idempotent, and never touches the JSONB vector or the model name;
* the backfill and a concurrent dual-write cannot end up disagreeing --
  in **both** orderings, with two independent sessions;
* the existing ``plan_reindex()`` semantics are unchanged, and the
  backfill is a different job: the two selections do not overlap.
"""

import json
import os
import sys
import threading
from datetime import UTC, datetime
from uuid import UUID, uuid4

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


# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def engine():
    from sqlalchemy import create_engine

    eng = create_engine(os.environ["TEST_DATABASE_URL"], pool_size=5, max_overflow=5)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine):
    from sqlalchemy.orm import sessionmaker

    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as sess:
        yield sess


@pytest.fixture
def tenant(session):
    """A tenant with one alert, cleaned up afterwards.

    The fixture shares the session of the test: a second session would
    have to wait for the locks the test session still holds, and the
    cleanup would deadlock with it.
    """
    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.tenant import Tenant

    session.rollback()
    tenant_id = uuid4()
    session.add(Tenant(id=tenant_id, name=f"typed-a-{tenant_id.hex[:8]}"))
    session.flush()
    alert = NormalizedAlert(
        id=uuid4(),
        tenant_id=tenant_id,
        fingerprint=f"fp-{uuid4().hex[:8]}",
        time_bucket="2026-12-01T10:00:00Z",
        source="siem",
        title="a suspicious alert",
        description="suspicious powershell execution",
        severity="high",
        status="NORMALIZED",
        detected_at=datetime.now(UTC),
        normalized_payload={},
        lifecycle_state="new",
        tags=[],
    )
    session.add(alert)
    session.commit()
    alert_id = alert.id
    yield tenant_id, alert_id
    session.rollback()
    from app.db.models.alert_embedding import AlertEmbedding

    session.query(AlertEmbedding).filter(AlertEmbedding.tenant_id == tenant_id).delete()
    session.query(NormalizedAlert).filter(NormalizedAlert.tenant_id == tenant_id).delete()
    session.query(Tenant).filter(Tenant.id == tenant_id).delete()
    session.commit()


def _profile(dimensions: int, model: str = "custom-e5"):
    """A profile of an unknown family: the dimension is explicit."""
    from app.services.embedding import resolve_profile

    return resolve_profile(model, dimensions)


def _vector(dimensions: int, seed: float = 0.5):
    return [seed + index / 1000.0 for index in range(dimensions)]


def _insert_raw_embedding(session, *, tenant_id, alert_id, model_name, raw_jsonb, row_id=None):
    """Insert an embedding row directly, bypassing every validation.

    This is how a malformed row is created: the JSONB column accepts
    anything, and the point of the backfill is to cope with what is
    actually stored.  The value is serialised as JSON, so a Python string
    becomes a JSON *string* -- a stored value that is not an array.

    ``row_id`` may be given to control the row's position in the
    deterministic ``(tenant_id, id)`` order of the selection.
    """
    from sqlalchemy import text

    row_id = row_id or uuid4()
    session.execute(
        text(
            """
            INSERT INTO alert_embeddings
                (id, alert_id, tenant_id, model_name, vector, text_source, embedding_v)
            VALUES (:id, :alert_id, :tenant_id, :model_name, CAST(:v AS jsonb), 'alert_summary', NULL)
            """
        ),
        {
            "id": str(row_id),
            "alert_id": str(alert_id),
            "tenant_id": str(tenant_id),
            "model_name": model_name,
            "v": json.dumps(raw_jsonb),
        },
    )
    session.commit()
    return row_id


def _ordered_ids(count: int, start: int = 1):
    """Row ids whose ``(tenant_id, id)`` order is exactly the given order.

    The selection is ordered by ``(tenant_id, id)`` and the id is a UUID,
    so a random id would land at a random position.  These ids are
    ``UUID(int=n)``: their sort order is their numeric order, which lets
    a test put a row at a known position in the selection.
    """
    return [UUID(int=start + offset) for offset in range(count)]


def _stored(session, row_id):
    """The stored row as plain values."""
    from sqlalchemy import text

    row = session.execute(
        text(
            """
            SELECT e.model_name, e.vector::text, e.embedding_v::text, vector_dims(e.embedding_v),
                   na.embedding::text
              FROM alert_embeddings e
              LEFT JOIN normalized_alerts na ON na.id = e.alert_id
             WHERE e.id = :id
            """
        ),
        {"id": str(row_id)},
    ).fetchone()
    return row


def _jsonb_digest(session, tenant_id):
    """A digest of every JSONB vector and model name of the tenant."""
    from sqlalchemy import text

    return session.execute(
        text(
            """
            SELECT md5(string_agg(e.model_name || ':' || e.vector::text, '|' ORDER BY e.id))
              FROM alert_embeddings e
             WHERE e.tenant_id = :tenant_id
            """
        ),
        {"tenant_id": str(tenant_id)},
    ).scalar_one()


# --------------------------------------------------------------------------
# 1. Schema
# --------------------------------------------------------------------------


def test_the_typed_column_is_nullable_and_unconstrained_in_the_database(session, tenant):
    from sqlalchemy import text

    _tenant_id, _alert_id = tenant
    column = session.execute(
        text(
            """
            SELECT udt_name, is_nullable, character_maximum_length
              FROM information_schema.columns
             WHERE table_name = 'alert_embeddings' AND column_name = 'embedding_v'
            """
        )
    ).fetchone()
    assert column is not None, "the typed column does not exist in the database"
    assert column[0] == "vector", column
    # Unconstrained: no dimension is encoded in the type.
    assert column[2] is None, column

    assert session.execute(
        text(
            """
            SELECT is_nullable FROM information_schema.columns
             WHERE table_name = 'alert_embeddings' AND column_name = 'embedding_v'
            """
        )
    ).scalar_one() == "YES"


def test_different_supported_dimensions_coexist_in_the_unconstrained_column(session, tenant):
    """A 384-, a 768- and a 1024-dimensional vector live in one column."""
    from app.vector.store import VectorStore

    tenant_id, _alert_id = tenant
    from sqlalchemy import text

    store = VectorStore()
    dims = {}
    for dimension in (384, 768, 1024):
        # a separate alert per dimension
        setup_alert_id = _make_alert(session, tenant_id)
        store.upsert(
            session,
            tenant_id=tenant_id,
            alert_id=setup_alert_id,
            model_name=_profile(dimension).profile_id,
            vector=_vector(dimension),
            profile=_profile(dimension),
        )
        session.commit()
        dims[dimension] = session.execute(
            text("SELECT vector_dims(embedding_v) FROM alert_embeddings WHERE alert_id = :a"),
            {"a": str(setup_alert_id)},
        ).scalar_one()
    assert dims == {384: 384, 768: 768, 1024: 1024}, dims


def _make_alert(session, tenant_id):
    """Add one more alert to the tenant and return its id."""
    from app.db.models.normalized_alert import NormalizedAlert

    alert = NormalizedAlert(
        id=uuid4(),
        tenant_id=tenant_id,
        fingerprint=f"fp-{uuid4().hex[:8]}",
        time_bucket="2026-12-01T10:00:00Z",
        source="siem",
        title="another alert",
        description=None,
        severity="low",
        status="NORMALIZED",
        detected_at=datetime.now(UTC),
        normalized_payload={},
        lifecycle_state="new",
        tags=[],
    )
    session.add(alert)
    session.commit()
    return alert.id


def test_existing_jsonb_only_rows_remain_readable(session, tenant):
    """A row written before the typed column existed is still readable."""
    from app.db.models.alert_embedding import AlertEmbedding

    tenant_id, alert_id = tenant
    row_id = _insert_raw_embedding(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=_profile(3).profile_id,
        raw_jsonb=[0.1, 0.2, 0.3],
    )

    row = session.query(AlertEmbedding).filter(AlertEmbedding.id == row_id).one()
    assert list(row.vector) == [0.1, 0.2, 0.3]
    assert row.model_name == _profile(3).profile_id
    assert row.embedding_v is None, "a JSONB-only row has no typed vector yet"


# --------------------------------------------------------------------------
# 2. The atomic dual write
# --------------------------------------------------------------------------


def test_the_upsert_writes_both_representations(session, tenant):
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    profile = _profile(3)
    vector = [0.1, 0.2, 0.3]

    VectorStore().upsert(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        vector=vector,
        profile=profile,
    )
    session.commit()

    model_name, jsonb_text, typed_text, dims, _legacy = _stored(session, _row_id(session, alert_id))
    assert model_name == profile.profile_id
    assert json.loads(jsonb_text) == vector
    assert typed_text is not None, "the typed column was not written"
    assert dims == 3
    assert [round(float(v), 6) for v in json.loads(typed_text)] == vector


def _row_id(session, alert_id):
    from sqlalchemy import text

    return session.execute(
        text("SELECT id FROM alert_embeddings WHERE alert_id = :a"), {"a": str(alert_id)}
    ).scalar_one()


def test_the_upsert_updates_both_representations_of_an_existing_row(session, tenant):
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    profile = _profile(3)
    store = VectorStore()

    store.upsert(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        vector=[0.1, 0.2, 0.3],
        profile=profile,
    )
    session.commit()

    newer = _profile(3, model="custom-e5-b")
    store.upsert(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=newer.profile_id,
        vector=[0.4, 0.5, 0.6],
        profile=newer,
    )
    session.commit()

    row_id = _row_id(session, alert_id)
    model_name, jsonb_text, typed_text, dims, _legacy = _stored(session, row_id)
    assert model_name == newer.profile_id, "the profile must be updated too"
    assert json.loads(jsonb_text) == [0.4, 0.5, 0.6]
    assert [round(float(v), 6) for v in json.loads(typed_text)] == [0.4, 0.5, 0.6]
    assert dims == 3


def test_the_upsert_refuses_a_wrong_dimension(session, tenant):
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    profile = _profile(3)
    with pytest.raises(ValueError, match="dimensions"):
        VectorStore().upsert(
            session,
            tenant_id=tenant_id,
            alert_id=alert_id,
            model_name=profile.profile_id,
            vector=[0.1, 0.2],
            profile=profile,
        )
    session.rollback()
    assert session.query(_embedding_model()).filter_by(alert_id=alert_id).count() == 0


def test_the_upsert_refuses_non_finite_values(session, tenant):
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    profile = _profile(3)
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="finite"):
            VectorStore().upsert(
                session,
                tenant_id=tenant_id,
                alert_id=alert_id,
                model_name=profile.profile_id,
                vector=[0.1, bad, 0.3],
                profile=profile,
            )
        session.rollback()
    assert session.query(_embedding_model()).filter_by(alert_id=alert_id).count() == 0


def test_the_upsert_refuses_an_empty_or_non_numeric_vector(session, tenant):
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    profile = _profile(3)
    with pytest.raises(ValueError, match="non-empty"):
        VectorStore().upsert(
            session, tenant_id=tenant_id, alert_id=alert_id, model_name=profile.profile_id, vector=[]
        )
    session.rollback()
    with pytest.raises(ValueError, match="only numbers"):
        VectorStore().upsert(
            session,
            tenant_id=tenant_id,
            alert_id=alert_id,
            model_name=profile.profile_id,
            vector=[0.1, "x", 0.3],
        )
    session.rollback()
    with pytest.raises(ValueError, match="only numbers"):
        VectorStore().upsert(
            session,
            tenant_id=tenant_id,
            alert_id=alert_id,
            model_name=profile.profile_id,
            vector=[0.1, True, 0.3],
        )
    session.rollback()
    assert session.query(_embedding_model()).filter_by(alert_id=alert_id).count() == 0


def _embedding_model():
    from app.db.models.alert_embedding import AlertEmbedding

    return AlertEmbedding


def _alert_model():
    from app.db.models.normalized_alert import NormalizedAlert

    return NormalizedAlert


def test_the_upsert_refuses_a_vector_beyond_the_storage_limit(session, tenant):
    """pgvector refuses more than 16 000 dimensions -- the refusal is ours."""
    from app.services.embedding import MAX_VECTOR_DIMENSIONS
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    with pytest.raises(ValueError, match="dimensions"):
        VectorStore().upsert(
            session,
            tenant_id=tenant_id,
            alert_id=alert_id,
            model_name="ollama:custom-e5:16001:none:8000",
            vector=[0.1] * (MAX_VECTOR_DIMENSIONS + 1),
        )
    session.rollback()
    assert session.query(_embedding_model()).filter_by(alert_id=alert_id).count() == 0


def test_a_profile_above_the_storage_limit_is_refused():
    """The profile contract fails closed above the storage limit."""
    from app.services.embedding import (
        MAX_VECTOR_DIMENSIONS,
        EmbeddingContractError,
        resolve_profile,
    )

    with pytest.raises(EmbeddingContractError, match="exceeds the maximum"):
        resolve_profile("custom-e5", MAX_VECTOR_DIMENSIONS + 1)
    # The limit itself is still a legal dimension.
    profile = resolve_profile("custom-e5", MAX_VECTOR_DIMENSIONS)
    assert profile.dimensions == MAX_VECTOR_DIMENSIONS


def test_a_typed_write_failure_rolls_the_whole_upsert_back(session, tenant):
    """The JSONB column is never left updated while the typed one is stale.

    The value below is finite and numeric, so it passes every validation,
    but it is outside the range of the float32 the vector storage keeps.
    pgvector refuses it -- and the refusal must abort the *whole* upsert,
    so the previously stored JSONB vector survives untouched.

    The refusal is asserted on the *database error contract* -- the
    exception class and the SQLSTATE -- and never on the error text: the
    message depends on the pgvector version, the contract does not.
    """
    from sqlalchemy import exc as sa_exc

    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    profile = _profile(3)
    store = VectorStore()

    store.upsert(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        vector=[0.1, 0.2, 0.3],
        profile=profile,
    )
    session.commit()
    row_id = _row_id(session, alert_id)

    with pytest.raises(sa_exc.DataError) as excinfo:
        store.upsert(
            session,
            tenant_id=tenant_id,
            alert_id=alert_id,
            model_name=profile.profile_id,
            vector=[1e300, 0.2, 0.3],
            profile=profile,
        )

    # End the failed transaction BEFORE any assertion runs.  The session
    # must not keep the row lock while the checks below execute, and a
    # failing assertion must never leave the transaction open.
    session.rollback()

    # The database refused the value, and it refused it as invalid data.
    # The exact SQLSTATE inside the data-exception class depends on the
    # pgvector version, and both spellings are the same rejection of the
    # same value:
    #
    #   * pgvector < 0.7 parses the element and then rejects the
    #     resulting infinity -- a plain data exception, 22000,
    #     "infinite value not allowed in vector";
    #   * pgvector >= 0.7 detects the out-of-range literal while parsing
    #     and reports a numeric value out of range -- 22003,
    #     '"1e+300" is out of range for type vector'.
    #
    # So the contract is asserted on the exception class and on the
    # code, never on the message text, which is version-specific.
    orig = getattr(excinfo.value, "orig", None)
    assert orig is not None, "the database error must be preserved as the cause"
    sqlstate = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    assert sqlstate in {"22000", "22003"}, (
        f"expected a data-exception SQLSTATE (22000 or 22003), got {sqlstate!r}: {orig}"
    )

    model_name, jsonb_text, typed_text, _dims, _legacy = _stored(session, row_id)
    assert json.loads(jsonb_text) == [0.1, 0.2, 0.3], "the JSONB vector must be untouched"
    assert [round(float(v), 6) for v in json.loads(typed_text)] == [0.1, 0.2, 0.3]
    assert model_name == profile.profile_id


def test_the_upsert_accepts_a_matching_profile_identity(session, tenant):
    """The stored identity and the profile are the same identity."""
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    profile = _profile(3)
    VectorStore().upsert(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        vector=[0.1, 0.2, 0.3],
        profile=profile,
    )
    session.commit()

    model_name, jsonb_text, typed_text, dims, _legacy = _stored(session, _row_id(session, alert_id))
    assert model_name == profile.profile_id
    assert json.loads(jsonb_text) == [0.1, 0.2, 0.3]
    assert [round(float(v), 6) for v in json.loads(typed_text)] == [0.1, 0.2, 0.3]
    assert dims == 3


def test_the_upsert_refuses_a_mismatched_profile_identity(session, tenant):
    """A vector must not be published under the identity of another space."""
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    profile = _profile(3)
    other = _profile(3, model="custom-e5-other")
    assert other.profile_id != profile.profile_id

    with pytest.raises(ValueError, match="not the identity of the profile"):
        VectorStore().upsert(
            session,
            tenant_id=tenant_id,
            alert_id=alert_id,
            model_name=other.profile_id,
            vector=[0.1, 0.2, 0.3],
            profile=profile,
        )
    session.rollback()
    # Nothing was created.
    assert session.query(_embedding_model()).filter_by(alert_id=alert_id).count() == 0


def test_a_mismatched_identity_does_not_modify_an_existing_row(session, tenant):
    """The identity is checked before the first write."""
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    profile = _profile(3)
    other = _profile(3, model="custom-e5-other")
    store = VectorStore()

    store.upsert(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        vector=[0.1, 0.2, 0.3],
        profile=profile,
    )
    session.commit()
    row_id = _row_id(session, alert_id)

    with pytest.raises(ValueError, match="not the identity of the profile"):
        store.upsert(
            session,
            tenant_id=tenant_id,
            alert_id=alert_id,
            model_name=other.profile_id,
            vector=[0.9, 0.9, 0.9],
            profile=profile,
        )
    session.rollback()

    # Neither the JSONB vector nor the typed vector changed.
    model_name, jsonb_text, typed_text, dims, _legacy = _stored(session, row_id)
    assert model_name == profile.profile_id
    assert json.loads(jsonb_text) == [0.1, 0.2, 0.3]
    assert [round(float(v), 6) for v in json.loads(typed_text)] == [0.1, 0.2, 0.3]
    assert dims == 3


def test_the_cross_tenant_guard_is_unchanged_by_the_identity_check(session, tenant):
    """A cross-tenant upsert still fails with the cross-tenant error."""
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    profile = _profile(3)
    store = VectorStore()
    store.upsert(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        vector=[0.1, 0.2, 0.3],
        profile=profile,
    )
    session.commit()

    other_tenant = uuid4()
    with pytest.raises(ValueError, match="another tenant"):
        store.upsert(
            session,
            tenant_id=other_tenant,
            alert_id=alert_id,
            # The identity MATCHES the profile here: the refusal must
            # come from the cross-tenant guard, not from the identity
            # check.
            model_name=profile.profile_id,
            vector=[0.9, 0.9, 0.9],
            profile=profile,
        )
    session.rollback()

    row_id = _row_id(session, alert_id)
    model_name, jsonb_text, typed_text, _dims, _legacy = _stored(session, row_id)
    assert model_name == profile.profile_id
    assert json.loads(jsonb_text) == [0.1, 0.2, 0.3]
    assert [round(float(v), 6) for v in json.loads(typed_text)] == [0.1, 0.2, 0.3]


def test_the_cross_tenant_guard_is_preserved(session, tenant):
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    profile = _profile(3)
    store = VectorStore()
    store.upsert(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        vector=[0.1, 0.2, 0.3],
        profile=profile,
    )
    session.commit()

    other_tenant = uuid4()
    with pytest.raises(ValueError, match="another tenant"):
        store.upsert(
            session,
            tenant_id=other_tenant,
            alert_id=alert_id,
            model_name=profile.profile_id,
            vector=[0.9, 0.9, 0.9],
            profile=profile,
        )
    session.rollback()

    row_id = _row_id(session, alert_id)
    _model_name, jsonb_text, typed_text, _dims, _legacy = _stored(session, row_id)
    assert json.loads(jsonb_text) == [0.1, 0.2, 0.3]
    assert [round(float(v), 6) for v in json.loads(typed_text)] == [0.1, 0.2, 0.3]


def test_the_text_source_and_the_timestamp_behaviour_are_preserved(session, tenant):
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    profile = _profile(3)
    VectorStore().upsert(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        vector=[0.1, 0.2, 0.3],
        text_source="alert_summary",
        profile=profile,
    )
    session.commit()

    row = session.query(_embedding_model()).filter_by(alert_id=alert_id).one()
    assert row.text_source == "alert_summary"
    assert row.created_at is not None


# --------------------------------------------------------------------------
# 3. The dedicated backfill
# --------------------------------------------------------------------------


def _seed_rows(session, tenant_id, rows):
    """Insert embedding rows directly: (model_name, raw_jsonb)."""
    created = []
    for model_name, raw in rows:
        alert_id = _make_alert(session, tenant_id)
        row_id = _insert_raw_embedding(
            session,
            tenant_id=tenant_id,
            alert_id=alert_id,
            model_name=model_name,
            raw_jsonb=raw,
        )
        created.append((row_id, alert_id, model_name, raw))
    return created


def test_the_backfill_selects_the_same_profile_rows_with_a_null_typed_column(session, tenant):
    """The two jobs are different: the re-index does not select these rows."""
    from app.services.reindex import plan_reindex
    from app.services.vector_backfill import count_backfill_targets, select_backfill_rows

    tenant_id, alert_id = tenant
    profile = _profile(3)
    row_id = _insert_raw_embedding(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        raw_jsonb=[0.1, 0.2, 0.3],
    )

    selected = select_backfill_rows(session, tenant_id=tenant_id, batch_size=100)
    assert row_id in {c.id for c in selected}
    assert count_backfill_targets(session, tenant_id=tenant_id) == 1

    # The re-index plan does NOT select it: the row exists and its profile
    # is current, so neither branch of the re-index predicate fires.
    reindexed = {t.alert_id for t in plan_reindex(session, profile=profile, tenant_id=tenant_id)}
    assert alert_id not in reindexed


def test_plan_reindex_behaviour_is_unchanged(session, tenant):
    """A row of another profile is still re-indexed; a current one is not."""
    from app.services.reindex import count_reindex_targets, plan_reindex

    tenant_id, alert_id = tenant
    profile = _profile(3)

    # A row of another profile: the re-index selects it.
    other = _profile(3, model="custom-e5-other")
    _insert_raw_embedding(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=other.profile_id,
        raw_jsonb=[0.1, 0.2, 0.3],
    )
    targets = plan_reindex(session, profile=profile, tenant_id=tenant_id)
    assert alert_id in {t.alert_id for t in targets}
    assert count_reindex_targets(session, profile=profile, tenant_id=tenant_id) == len(targets)

    # A row of the current profile with a NULL typed column: not selected.
    current_alert = _make_alert(session, tenant_id)
    _insert_raw_embedding(
        session,
        tenant_id=tenant_id,
        alert_id=current_alert,
        model_name=profile.profile_id,
        raw_jsonb=[0.4, 0.5, 0.6],
    )
    targets = plan_reindex(session, profile=profile, tenant_id=tenant_id)
    assert current_alert not in {t.alert_id for t in targets}


def test_valid_rows_of_supported_dimensions_are_converted(session, tenant):
    from app.services.vector_backfill import backfill_batch

    tenant_id, _alert_id = tenant
    created = _seed_rows(
        session,
        tenant_id,
        [
            (_profile(3).profile_id, [0.1, 0.2, 0.3]),
            (_profile(4).profile_id, [0.1, 0.2, 0.3, 0.4]),
            (_profile(5).profile_id, [0.1, 0.2, 0.3, 0.4, 0.5]),
        ],
    )

    report = backfill_batch(session, tenant_id=tenant_id, batch_size=100)
    assert report.planned == 3
    assert report.converted == 3
    assert report.rejected == 0
    assert report.ok

    dims = []
    for row_id, _alert, _model, raw in created:
        _model_name, _jsonb, typed_text, dims_of_row, _legacy = _stored(session, row_id)
        assert typed_text is not None
        assert dims_of_row == len(raw)
        dims.append(dims_of_row)
    assert sorted(dims) == [3, 4, 5]


def test_the_backfill_preserves_the_jsonb_vector_and_the_model_name(session, tenant):
    from app.services.vector_backfill import backfill_batch

    tenant_id, _alert_id = tenant
    created = _seed_rows(
        session,
        tenant_id,
        [
            (_profile(3).profile_id, [0.1, 0.2, 0.3]),
            (_profile(3).profile_id, [0.9, 0.8, 0.7]),
        ],
    )
    before = {row_id: _stored(session, row_id) for row_id, _a, _m, _r in created}
    digest_before = _jsonb_digest(session, tenant_id)

    report = backfill_batch(session, tenant_id=tenant_id, batch_size=100)
    session.commit()
    assert report.converted == 2

    digest_after = _jsonb_digest(session, tenant_id)
    assert digest_after == digest_before, "the JSONB vector or the model name changed"

    for row_id, _a, _m, _r in created:
        model_name, jsonb_text, _typed, _dims, _legacy = _stored(session, row_id)
        assert model_name == before[row_id][0]
        assert jsonb_text == before[row_id][1]


def test_the_backfill_never_deletes_a_row_and_never_touches_the_legacy_column(session, tenant):
    from app.services.vector_backfill import backfill_batch

    tenant_id, alert_id = tenant
    profile = _profile(3)
    _insert_raw_embedding(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        raw_jsonb=[0.1, 0.2, 0.3],
    )

    from sqlalchemy import text

    legacy_before = session.execute(
        text("SELECT embedding::text FROM normalized_alerts WHERE id = :a"),
        {"a": str(alert_id)},
    ).scalar_one()
    count_before = session.execute(
        text("SELECT count(*) FROM alert_embeddings WHERE tenant_id = :t"),
        {"t": str(tenant_id)},
    ).scalar_one()

    backfill_batch(session, tenant_id=tenant_id, batch_size=100)
    session.commit()

    count_after = session.execute(
        text("SELECT count(*) FROM alert_embeddings WHERE tenant_id = :t"),
        {"t": str(tenant_id)},
    ).scalar_one()
    legacy_after = session.execute(
        text("SELECT embedding::text FROM normalized_alerts WHERE id = :a"),
        {"a": str(alert_id)},
    ).scalar_one()
    assert count_after == count_before
    assert legacy_after == legacy_before, "the legacy 384-dimensional column must be untouched"


def test_the_backfill_never_re_embeds(session, tenant, monkeypatch):
    """The conversion never contacts the embedding provider."""
    import app.services.embedding as embedding_service

    def _explode(*args, **kwargs):
        raise AssertionError("the backfill must not embed anything")

    monkeypatch.setattr(embedding_service, "embed", _explode)
    monkeypatch.setattr(embedding_service, "embed_document", _explode)
    monkeypatch.setattr(embedding_service, "embed_query", _explode)

    from app.services.vector_backfill import backfill_batch

    tenant_id, _alert_id = tenant
    _seed_rows(session, tenant_id, [(_profile(3).profile_id, [0.1, 0.2, 0.3])])
    report = backfill_batch(session, tenant_id=tenant_id, batch_size=100)
    assert report.converted == 1


def test_the_backfill_is_bounded_and_deterministic(session, tenant):
    from app.services.vector_backfill import backfill_batch, select_backfill_rows

    tenant_id, _alert_id = tenant
    _seed_rows(
        session,
        tenant_id,
        [(_profile(3).profile_id, [0.1, 0.2, 0.3]) for _ in range(5)],
    )

    # A bounded batch selects at most batch_size rows.
    selected = select_backfill_rows(session, tenant_id=tenant_id, batch_size=2)
    assert len(selected) == 2

    # The order is deterministic: (tenant_id, id).
    again = select_backfill_rows(session, tenant_id=tenant_id, batch_size=10)
    assert [(c.tenant_id, c.id) for c in again] == sorted(
        (c.tenant_id, c.id) for c in again
    )
    ordered = select_backfill_rows(session, tenant_id=tenant_id, batch_size=10)
    assert [c.id for c in ordered] == [c.id for c in again]

    report = backfill_batch(session, tenant_id=tenant_id, batch_size=2)
    assert report.planned == 2
    assert report.converted == 2
    session.commit()

    remaining = select_backfill_rows(session, tenant_id=tenant_id, batch_size=10)
    assert len(remaining) == 3


def test_excluded_rejected_rows_do_not_consume_batch_slots(session, tenant):
    """A continuation run must not re-select the rows it already rejected.

    Without the exclusion in the *selection*, a permanently malformed row
    is picked up by every run, occupies a batch slot every time and
    starves the valid rows behind it in the deterministic order.  The
    batch limit would then be spent on rows that can never be
    converted.
    """
    from app.services.vector_backfill import backfill_batch, select_backfill_rows

    tenant_id, _alert_id = tenant
    profile = _profile(3)

    # Five malformed rows first, four valid rows after them -- more
    # malformed rows than the batch size.
    ids = _ordered_ids(9)
    malformed_ids = ids[:5]
    valid_ids = ids[5:]
    for row_id in malformed_ids:
        alert_id = _make_alert(session, tenant_id)
        _insert_raw_embedding(
            session,
            tenant_id=tenant_id,
            alert_id=alert_id,
            model_name=profile.profile_id,
            raw_jsonb={"not": "an array"},
            row_id=row_id,
        )
    for row_id in valid_ids:
        alert_id = _make_alert(session, tenant_id)
        _insert_raw_embedding(
            session,
            tenant_id=tenant_id,
            alert_id=alert_id,
            model_name=profile.profile_id,
            raw_jsonb=[0.1, 0.2, 0.3],
            row_id=row_id,
        )

    # The selection really is in the intended order.
    selected = select_backfill_rows(session, tenant_id=tenant_id, batch_size=100)
    assert [c.id for c in selected] == ids, [c.id for c in selected]

    # Run 1: the batch is filled with malformed rows only.
    first = backfill_batch(session, tenant_id=tenant_id, batch_size=3)
    session.commit()
    assert first.planned == 3
    assert first.converted == 0
    assert first.rejected == 3
    first_rejections = [(r.alert_embeddings_id, r.reason) for r in first.rejections]
    assert {row_id for row_id, _reason in first_rejections} == set(malformed_ids[:3])
    assert {reason for _row_id, reason in first_rejections} == {"not_a_json_array"}

    # Run 2: the same rows are excluded.  They must NOT be selected
    # again -- the batch slots must go to rows that have not been
    # examined yet, so the valid rows behind them become reachable.
    second = backfill_batch(
        session,
        tenant_id=tenant_id,
        batch_size=3,
        exclude=first_rejections,
    )
    session.commit()
    assert second.planned == 3, "the excluded rows consumed the batch slots"
    assert second.converted == 1, "the valid row behind the rejected ones was starved"
    assert second.rejected == 2
    second_rejections = [(r.alert_embeddings_id, r.reason) for r in second.rejections]
    assert not ({row_id for row_id, _r in second_rejections} & set(malformed_ids[:3])), (
        "a previously rejected row was selected again"
    )

    # The first valid row is converted.
    assert _stored(session, valid_ids[0])[2] is not None
    # The excluded rows are still NULL and untouched.
    for row_id in malformed_ids[:3]:
        assert _stored(session, row_id)[2] is None

    # Repeated continuation makes progress and terminates.
    known = list(first_rejections) + list(second_rejections)
    converted = second.converted
    for _ in range(10):
        report = backfill_batch(
            session, tenant_id=tenant_id, batch_size=3, exclude=known
        )
        session.commit()
        converted += report.converted
        known.extend((r.alert_embeddings_id, r.reason) for r in report.rejections)
        if report.planned == 0:
            break
    assert converted == 4, converted
    assert report.planned == 0, "the continuation did not terminate"
    # Every valid row was converted, every malformed row stayed NULL.
    for row_id in valid_ids:
        assert _stored(session, row_id)[2] is not None
    for row_id in malformed_ids:
        assert _stored(session, row_id)[2] is None


def test_a_full_retry_reconsiders_a_repaired_row(session, tenant):
    """A later run without exclusions looks at a repaired row again.

    The exclusion is run-scoped, not a property of the row: a rejected
    row keeps its NULL typed column and its original source, so a run
    that excludes nothing selects it again -- and converts it once the
    source has been repaired.
    """
    from sqlalchemy import text

    from app.services.vector_backfill import backfill_batch

    tenant_id, _alert_id = tenant
    profile = _profile(3)
    alert_id = _make_alert(session, tenant_id)
    row_id = _insert_raw_embedding(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        raw_jsonb={"not": "an array"},
    )

    first = backfill_batch(session, tenant_id=tenant_id, batch_size=10)
    session.commit()
    assert first.rejected == 1
    assert first.rejections[0].reason == "not_a_json_array"
    assert _stored(session, row_id)[2] is None

    # The source is repaired.
    session.execute(
        text("UPDATE alert_embeddings SET vector = CAST(:v AS jsonb) WHERE id = :id"),
        {"v": json.dumps([0.1, 0.2, 0.3]), "id": str(row_id)},
    )
    session.commit()

    # A full retry -- no exclusions -- converts the repaired row.
    retry = backfill_batch(session, tenant_id=tenant_id, batch_size=10)
    session.commit()
    assert retry.planned == 1
    assert retry.converted == 1
    assert retry.rejected == 0
    assert _stored(session, row_id)[2] is not None


def test_the_backfill_resumes_after_an_interruption_and_is_idempotent(session, tenant):
    from app.services.vector_backfill import backfill_batch, count_backfill_targets

    tenant_id, _alert_id = tenant
    _seed_rows(session, tenant_id, [(_profile(3).profile_id, [0.1, 0.2, 0.3]) for _ in range(5)])

    # The first run is interrupted after one batch: the work of the open
    # batch is lost, the committed batches survive.
    first = backfill_batch(session, tenant_id=tenant_id, batch_size=2)
    session.commit()
    assert first.converted == 2
    assert count_backfill_targets(session, tenant_id=tenant_id) == 3

    # The run continues where it stopped.
    total = first.converted
    while True:
        report = backfill_batch(session, tenant_id=tenant_id, batch_size=2)
        session.commit()
        total += report.converted
        if report.converted == 0:
            break
    assert total == 5
    assert count_backfill_targets(session, tenant_id=tenant_id) == 0

    # A second run changes nothing.
    again = backfill_batch(session, tenant_id=tenant_id, batch_size=100)
    session.commit()
    assert again.planned == 0
    assert again.converted == 0
    assert again.rejected == 0


def test_a_huge_json_integer_is_rejected_and_does_not_abort_the_batch(session, tenant):
    """A JSON integer that no float can hold must not abort the batch.

    A JSON integer is unbounded: ``float(10 ** 400)`` raises
    ``OverflowError``.  Before the fix that exception escaped the
    classification, so it aborted the whole batch -- every valid row
    behind it stayed unconverted.
    """
    from app.services.vector_backfill import backfill_batch

    tenant_id, _alert_id = tenant
    profile = _profile(3)

    huge_alert = _make_alert(session, tenant_id)
    huge_id = _insert_raw_embedding(
        session,
        tenant_id=tenant_id,
        alert_id=huge_alert,
        model_name=profile.profile_id,
        raw_jsonb=[10**400, 0.2, 0.3],
    )
    valid_alert = _make_alert(session, tenant_id)
    valid_id = _insert_raw_embedding(
        session,
        tenant_id=tenant_id,
        alert_id=valid_alert,
        model_name=profile.profile_id,
        raw_jsonb=[0.1, 0.2, 0.3],
    )

    report = backfill_batch(session, tenant_id=tenant_id, batch_size=100)
    session.commit()

    # The absurd component is recorded with a reason, not with a crash.
    assert report.rejected == 1
    assert report.rejections[0].alert_embeddings_id == huge_id
    assert report.rejections[0].reason == "float32_overflow"
    # The valid row of the same batch was still converted.
    assert report.converted == 1
    assert report.planned == 2
    assert _stored(session, valid_id)[2] is not None
    # The malformed row stays NULL and is not clamped or truncated.
    assert _stored(session, huge_id)[2] is None
    assert json.loads(_stored(session, huge_id)[1])[0] == 10**400


def test_malformed_rows_are_recorded_and_not_converted(session, tenant):
    from app.services.vector_backfill import backfill_batch

    tenant_id, _alert_id = tenant
    profile_768 = _profile(768)

    cases = [
        (profile_768.profile_id, {"a": 1}, "not_a_json_array"),
        (profile_768.profile_id, "not-an-array", "not_a_json_array"),
        (profile_768.profile_id, 42, "not_a_json_array"),
        (profile_768.profile_id, [], "empty_array"),
        (profile_768.profile_id, [True, 0.1], "boolean_component"),
        (profile_768.profile_id, ["x", 0.1], "non_numeric_component"),
        (profile_768.profile_id, [None, 0.1], "non_numeric_component"),
        (profile_768.profile_id, ["NaN", 0.1], "non_finite_component"),
        (profile_768.profile_id, [1e300, 0.1], "float32_overflow"),
        (profile_768.profile_id, [0.1, 0.2, 0.3], "dimension_mismatch"),
        ("ollama:custom-e5:16001:none:8000", [0.1, 0.2, 0.3], "unsupported_dimension"),
        ("legacy-unknown-format", [0.1, 0.2, 0.3], "unknown_profile_dimension"),
    ]
    created = _seed_rows(session, tenant_id, [(model, raw) for model, raw, _r in cases])

    report = backfill_batch(session, tenant_id=tenant_id, batch_size=100)
    session.commit()

    reasons = report.reason_counts()
    for _model, _raw, expected_reason in cases:
        assert reasons.get(expected_reason, 0) >= 1, (
            f"reason {expected_reason} was not reported: {reasons}"
        )

    # Not one malformed row was converted.
    for row_id, _alert, _model, _raw in created:
        _m, _j, typed_text, _dims, _legacy = _stored(session, row_id)
        assert typed_text is None, "a malformed row must not be converted"

    # The report is exportable.
    payload = json.loads(report.to_json())
    assert payload["rejected"] == len(created)
    assert payload["reason_counts"]
    assert "alert_embeddings_id" in payload["rejections"][0]
    csv_text = report.to_csv()
    assert csv_text.splitlines()[0].startswith("alert_embeddings_id,")


def test_every_malformed_reason_is_enumerated(session, tenant):
    """The enumeration of the reasons and the reasons themselves agree."""
    from app.services import vector_backfill as bf

    produced = {
        bf.REASON_NOT_AN_ARRAY,
        bf.REASON_EMPTY_ARRAY,
        bf.REASON_BOOLEAN_COMPONENT,
        bf.REASON_NON_NUMERIC_COMPONENT,
        bf.REASON_NON_FINITE_COMPONENT,
        bf.REASON_FLOAT32_OVERFLOW,
        bf.REASON_DIMENSION_MISMATCH,
        bf.REASON_UNSUPPORTED_DIMENSION,
        bf.REASON_UNKNOWN_PROFILE_DIMENSION,
    }
    assert produced == set(bf.MALFORMED_REASONS)
    assert set(bf.ALL_REASONS) == produced | {bf.REASON_CONVERSION_FAILED, bf.REASON_SOURCE_CHANGED}
    assert len(set(bf.ALL_REASONS)) == len(bf.ALL_REASONS), "duplicate reason"


def test_a_malformed_row_does_not_abort_the_batch(session, tenant):
    from app.services.vector_backfill import backfill_batch

    tenant_id, _alert_id = tenant
    profile = _profile(3)
    created = _seed_rows(
        session,
        tenant_id,
        [
            (profile.profile_id, [0.1, 0.2, 0.3]),
            (profile.profile_id, {"not": "an array"}),
            (profile.profile_id, [0.4, 0.5, 0.6]),
            (profile.profile_id, []),
            (profile.profile_id, [0.7, 0.8, 0.9]),
        ],
    )

    report = backfill_batch(session, tenant_id=tenant_id, batch_size=100)
    session.commit()

    assert report.planned == 5
    assert report.converted == 3, "the valid rows of the batch must still be converted"
    assert report.rejected == 2
    converted = [
        row_id
        for row_id, _a, _m, _r in created
        if _stored(session, row_id)[2] is not None
    ]
    assert len(converted) == 3


def test_the_backfill_is_tenant_scoped(session, tenant):
    from app.db.models.tenant import Tenant
    from app.services.vector_backfill import backfill_batch, count_backfill_targets

    tenant_id, _alert_id = tenant
    _seed_rows(session, tenant_id, [(_profile(3).profile_id, [0.1, 0.2, 0.3]) for _ in range(2)])

    other_tenant = uuid4()
    session.add(Tenant(id=other_tenant, name=f"typed-b-{other_tenant.hex[:8]}"))
    session.flush()
    other_alert = _make_alert(session, other_tenant)
    other_row = _insert_raw_embedding(
        session,
        tenant_id=other_tenant,
        alert_id=other_alert,
        model_name=_profile(3).profile_id,
        raw_jsonb=[0.1, 0.2, 0.3],
    )

    report = backfill_batch(session, tenant_id=tenant_id, batch_size=100)
    session.commit()
    assert report.converted == 2
    assert _stored(session, other_row)[2] is None, "another tenant must not be touched"
    assert count_backfill_targets(session, tenant_id=other_tenant) == 1

    # The other tenant's row is still convertible -- by its own tenant.
    other_report = backfill_batch(session, tenant_id=other_tenant, batch_size=100)
    session.commit()
    assert other_report.converted == 1
    assert _stored(session, other_row)[2] is not None

    # The clean-up of the fixture must not trip over the second tenant.
    session.query(_embedding_model()).filter(
        _embedding_model().tenant_id == other_tenant
    ).delete()
    session.query(_alert_model()).filter(_alert_model().tenant_id == other_tenant).delete()
    session.query(Tenant).filter(Tenant.id == other_tenant).delete()
    session.commit()


def test_the_backfill_can_be_scoped_to_one_profile(session, tenant):
    from app.services.vector_backfill import backfill_batch

    tenant_id, _alert_id = tenant
    profile_a = _profile(3)
    profile_b = _profile(3, model="custom-e5-b")
    created = _seed_rows(
        session,
        tenant_id,
        [
            (profile_a.profile_id, [0.1, 0.2, 0.3]),
            (profile_b.profile_id, [0.4, 0.5, 0.6]),
        ],
    )

    report = backfill_batch(session, tenant_id=tenant_id, profile_id=profile_a.profile_id)
    session.commit()
    assert report.converted == 1
    for row_id, _a, model_name, _r in created:
        typed_text = _stored(session, row_id)[2]
        if model_name == profile_a.profile_id:
            assert typed_text is not None
        else:
            assert typed_text is None


def test_a_rejected_row_can_be_excluded_from_the_next_run(session, tenant):
    """An excluded row is not selected at all -- it is not just hidden.

    The exclusion happens in the selection, before ``LIMIT`` and before
    the row lock, so the row consumes no batch slot and is not locked.
    """
    from app.services.vector_backfill import backfill_batch, select_backfill_rows

    tenant_id, _alert_id = tenant
    profile = _profile(3)
    created = _seed_rows(
        session,
        tenant_id,
        [
            (profile.profile_id, [0.1, 0.2, 0.3]),
            (profile.profile_id, {"not": "an array"}),
        ],
    )
    malformed_id = created[1][0]

    first = backfill_batch(session, tenant_id=tenant_id, batch_size=100)
    session.commit()
    assert first.rejected == 1
    assert first.rejections[0].alert_embeddings_id == malformed_id

    # The malformed row is still NULL, so without the exclusion it would
    # be selected again.
    assert [c.id for c in select_backfill_rows(session, tenant_id=tenant_id, batch_size=100)] == [
        malformed_id
    ]

    # With the exclusion it is not selected at all.
    second = backfill_batch(
        session,
        tenant_id=tenant_id,
        batch_size=100,
        exclude=[(malformed_id, "not_a_json_array")],
    )
    session.commit()
    assert second.planned == 0
    assert second.converted == 0
    assert second.rejected == 0
    assert second.reason_counts().get("not_a_json_array", 0) == 0
    assert second.rejections == ()

    # The row itself was not touched.
    assert _stored(session, malformed_id)[2] is None


# --------------------------------------------------------------------------
# 4. The mandatory race tests
# --------------------------------------------------------------------------


def _two_sessions(engine):
    from sqlalchemy.orm import sessionmaker

    Session = sessionmaker(bind=engine, expire_on_commit=False)
    return Session(), Session()


def test_race_backfill_first_then_a_concurrent_upsert(engine, session, tenant):
    """A: the backfill takes the row first, a concurrent upsert follows.

    The upsert must block on the row lock the backfill holds, and when the
    backfill commits, the upsert must write the newer embedding into
    *both* representations.
    """
    from app.services.vector_backfill import select_backfill_rows

    tenant_id, alert_id = tenant
    profile = _profile(3)
    older = _profile(3, model="custom-e5-old")

    # A row of the older profile whose typed column is still NULL: the
    # row the backfill selects.
    _insert_raw_embedding(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=older.profile_id,
        raw_jsonb=[0.1, 0.2, 0.3],
    )

    backfill_session, writer_session = _two_sessions(engine)

    # The backfill takes the row first: the selection locks it.
    candidates = select_backfill_rows(backfill_session, tenant_id=tenant_id, batch_size=10)
    assert len(candidates) == 1

    finished = threading.Event()
    outcome: dict = {}

    def _writer():
        from app.vector.store import VectorStore as Store

        try:
            Store().upsert(
                writer_session,
                tenant_id=tenant_id,
                alert_id=alert_id,
                model_name=profile.profile_id,
                vector=[0.7, 0.8, 0.9],
                profile=profile,
            )
            writer_session.commit()
            outcome["ok"] = True
        except Exception as exc:  # pragma: no cover - the test asserts below
            outcome["error"] = exc
            writer_session.rollback()
        finally:
            finished.set()

    thread = threading.Thread(target=_writer)
    thread.start()

    # The writer must be blocked: the backfill holds the row lock.
    assert not finished.wait(timeout=1.0), "the concurrent upsert did not block on the row lock"

    # The backfill converts the row it holds.
    from app.services.vector_backfill import convert_backfill_row

    result, _verdict = convert_backfill_row(backfill_session, candidates[0])
    assert result == "converted"
    backfill_session.commit()

    # Now the writer proceeds.
    thread.join(timeout=30)
    assert finished.is_set(), "the concurrent upsert never finished"
    assert outcome.get("ok"), outcome.get("error")
    writer_session.close()
    backfill_session.close()

    check, _ = _two_sessions(engine)
    row_id = _row_id(check, alert_id)
    model_name, jsonb_text, typed_text, dims, _legacy = _stored(check, row_id)
    assert model_name == profile.profile_id
    assert json.loads(jsonb_text) == [0.7, 0.8, 0.9]
    assert [round(float(v), 6) for v in json.loads(typed_text)] == [0.7, 0.8, 0.9]
    assert dims == 3
    check.close()


def test_race_upsert_first_then_the_backfill(engine, session, tenant):
    """B: the upsert completes first, the backfill meets the converted row."""
    from app.services.vector_backfill import backfill_batch
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    older = _profile(3, model="custom-e5-old")
    newer = _profile(3, model="custom-e5-new")

    setup, _ = _two_sessions(engine)
    VectorStore().upsert(
        setup,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=older.profile_id,
        vector=[0.1, 0.2, 0.3],
        profile=older,
    )
    setup.commit()
    setup.close()

    writer_session, backfill_session = _two_sessions(engine)

    # The upsert completes first, in its own transaction.
    VectorStore().upsert(
        writer_session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=newer.profile_id,
        vector=[0.4, 0.5, 0.6],
        profile=newer,
    )
    writer_session.commit()

    # The backfill then encounters the row: it is converted already and
    # must not be selected.
    report = backfill_batch(backfill_session, tenant_id=tenant_id, batch_size=10)
    backfill_session.commit()
    assert report.planned == 0
    assert report.converted == 0

    writer_session.close()
    backfill_session.close()

    check, _ = _two_sessions(engine)
    row_id = _row_id(check, alert_id)
    model_name, jsonb_text, typed_text, _dims, _legacy = _stored(check, row_id)
    assert model_name == newer.profile_id
    assert json.loads(jsonb_text) == [0.4, 0.5, 0.6]
    assert [round(float(v), 6) for v in json.loads(typed_text)] == [0.4, 0.5, 0.6]
    check.close()


def test_a_stale_backfill_value_cannot_overwrite_a_concurrent_dual_write(engine, session, tenant):
    """The conditional update is the guarantee behind the two races.

    The backfill reads the row *without* the lock, a concurrent upsert
    writes a newer embedding, and only then does the backfill try to
    write.  The conditional update must match no row, so the newer
    embedding survives -- the stale value is never written.
    """
    from app.services.vector_backfill import convert_backfill_row, select_backfill_rows
    from app.vector.store import VectorStore

    tenant_id, alert_id = tenant
    older = _profile(3, model="custom-e5-old")
    newer = _profile(3, model="custom-e5-new")

    # A row of the older profile whose typed column is still NULL.
    _insert_raw_embedding(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=older.profile_id,
        raw_jsonb=[0.1, 0.2, 0.3],
    )

    backfill_session, writer_session = _two_sessions(engine)

    # The backfill reads the row without locking it.
    candidates = select_backfill_rows(
        backfill_session, tenant_id=tenant_id, batch_size=10, for_update=False
    )
    assert len(candidates) == 1

    # The concurrent upsert commits the newer embedding.
    VectorStore().upsert(
        writer_session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=newer.profile_id,
        vector=[0.4, 0.5, 0.6],
        profile=newer,
    )
    writer_session.commit()

    # Now the backfill tries to write its stale value.
    result, verdict = convert_backfill_row(backfill_session, candidates[0])
    backfill_session.commit()
    assert result == "conflict", result
    assert verdict.reason == "source_changed_concurrently"

    backfill_session.close()
    writer_session.close()

    check, _ = _two_sessions(engine)
    row_id = _row_id(check, alert_id)
    model_name, jsonb_text, typed_text, _dims, _legacy = _stored(check, row_id)
    assert model_name == newer.profile_id
    assert json.loads(jsonb_text) == [0.4, 0.5, 0.6]
    assert [round(float(v), 6) for v in json.loads(typed_text)] == [0.4, 0.5, 0.6]
    check.close()
