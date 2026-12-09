"""The typed-vector backfill operator command -- database backed.

These tests require a disposable PostgreSQL with the schema migrated
(``TEST_DATABASE_URL``).  Without it the module is skipped -- a skipped
test is never reported as a pass.  The CI workflow runs this module in
its own fail-closed gate (see ``.github/workflows/ci.yml``).

What is proved here:

* the command is dry-run by default and writes nothing in that mode;
* a mutation needs ``--apply`` **and** a second argument that repeats the
  tenant UUID exactly -- a missing or mismatched confirmation is refused
  before a database connection is opened;
* the run is fenced to one tenant and never touches another one;
* the active profile is resolved and reported, and no embedding provider
  is ever contacted;
* every batch runs in its own session, is committed and closed before the
  next batch opens, and a failed batch is rolled back and stops the run;
* a rejected row does not consume a batch slot of a later batch;
* a resume and a full retry are different: the resume does not examine the
  rows a previous report rejected, the full retry does;
* the run is bounded by ``--limit``;
* a run that cannot make progress (every remaining row is locked by
  another transaction) stops visibly and does not report success;
* the report is serialisable, replaced atomically, and carries the
  authoritative remaining count;
* the report never carries vector contents, credentials or alert payloads.
"""

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest

os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
SCRIPTS_DIR = BACKEND_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import backfill_typed_vectors as tool  # noqa: E402

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="requires TEST_DATABASE_URL (disposable PostgreSQL with migrations applied)",
    ),
]


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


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
    have to wait for the locks the test session still holds.
    """
    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.tenant import Tenant

    session.rollback()
    tenant_id = uuid4()
    session.add(Tenant(id=tenant_id, name=f"runner-{tenant_id.hex[:8]}"))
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


def _profile(dimensions: int = 3, model: str = "custom-e5"):
    """A profile of an unknown family: the dimension is explicit."""
    from app.services.embedding import resolve_profile

    return resolve_profile(model, dimensions)


def _active_profile():
    """The profile the deployment under test is configured with."""
    from app.services.embedding import active_profile

    return active_profile()


def _vector(dimensions: int, seed: float = 0.5):
    return [seed + index / 1000.0 for index in range(dimensions)]


def _make_alert(session, tenant_id):
    """Add one more alert to the tenant and return its id.

    ``alert_embeddings.alert_id`` is unique -- one embedding per alert --
    so every seeded row needs its own alert.
    """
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


def _insert_row(session, *, tenant_id, alert_id, model_name, raw_jsonb, row_id=None):
    """Insert an embedding row directly, bypassing every validation."""
    from sqlalchemy import text

    row_id = row_id or uuid4()
    session.execute(
        text(
            """
            INSERT INTO alert_embeddings
                (id, alert_id, tenant_id, model_name, vector, text_source, embedding_v)
            VALUES (:id, :alert_id, :tenant_id, :model_name, CAST(:v AS jsonb),
                    'alert_summary', NULL)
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


def _seed(session, tenant_id, alert_id, profile, count, *, malformed=0, model_name=None):
    """Seed ``count`` convertible rows (and ``malformed`` broken ones).

    Every row gets its own alert: ``alert_embeddings.alert_id`` is
    unique -- one embedding per alert.
    """
    ids = []
    for _ in range(count):
        ids.append(
            _insert_row(
                session,
                tenant_id=tenant_id,
                alert_id=_make_alert(session, tenant_id),
                model_name=model_name or profile.profile_id,
                raw_jsonb=_vector(profile.dimensions),
            )
        )
    for _ in range(malformed):
        ids.append(
            _insert_row(
                session,
                tenant_id=tenant_id,
                alert_id=_make_alert(session, tenant_id),
                model_name=model_name or profile.profile_id,
                raw_jsonb="not-an-array",
            )
        )
    return ids


def _typed_null_rows(session, tenant_id, profile_id):
    from sqlalchemy import text

    return int(
        session.execute(
            text(
                """
                SELECT count(*) FROM alert_embeddings
                 WHERE tenant_id = :tenant_id
                   AND model_name = :profile_id
                   AND embedding_v IS NULL
                """
            ),
            {"tenant_id": str(tenant_id), "profile_id": profile_id},
        ).scalar_one()
    )


def _converted_rows(session, tenant_id, profile_id):
    from sqlalchemy import text

    return int(
        session.execute(
            text(
                """
                SELECT count(*) FROM alert_embeddings
                 WHERE tenant_id = :tenant_id
                   AND model_name = :profile_id
                   AND embedding_v IS NOT NULL
                """
            ),
            {"tenant_id": str(tenant_id), "profile_id": profile_id},
        ).scalar_one()
    )


def _options(tenant_id, profile, **overrides):
    """A resolved set of run options for the command."""
    values = {
        "tenant_id": tenant_id,
        "profile_id": profile.profile_id,
        "profile": {
            "profile_id": profile.profile_id,
            "provider": profile.provider,
            "model": profile.model,
            "dimensions": profile.dimensions,
            "prefix_policy": profile.prefix_policy,
            "max_input_chars": profile.max_input_chars,
        },
        "batch_size": 100,
        "limit": None,
        "apply": False,
        "report_path": None,
        "resume_from": None,
        "full_retry": False,
        "max_report_entries": 1000,
    }
    values.update(overrides)
    return tool.RunOptions(**values)


class _RecordingSession:
    """A session that records what the runner did with it.

    The conversion service never commits -- the runner owns the
    transaction.  This proxy therefore records the ``commit``/``rollback``/
    ``close`` calls, so a test can prove that a batch is committed and
    closed before the next one is opened.
    """

    def __init__(self, inner, timeline):
        self._inner = inner
        self._timeline = timeline

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def commit(self):
        self._timeline.append("commit")
        return self._inner.commit()

    def rollback(self):
        self._timeline.append("rollback")
        return self._inner.rollback()

    def close(self):
        self._timeline.append("close")
        return self._inner.close()


class _RecordingFactory:
    """A session factory that records the order of the sessions."""

    def __init__(self, factory):
        self._factory = factory
        self.timeline: list[str] = []

    def __call__(self):
        self.timeline.append("open")
        return _RecordingSession(self._factory(), self.timeline)


def _recording_factory():
    from app.db.sync_session import SyncSessionLocal

    return _RecordingFactory(SyncSessionLocal)


def _forbid_the_provider(monkeypatch):
    """Make every embedding call an error."""
    import app.services.embedding as embedding_service

    def _explode(*args, **kwargs):
        raise AssertionError("the backfill must not embed anything")

    monkeypatch.setattr(embedding_service, "embed", _explode)
    monkeypatch.setattr(embedding_service, "embed_document", _explode)
    monkeypatch.setattr(embedding_service, "embed_query", _explode)


# ---------------------------------------------------------------------------
# 1. The command line
# ---------------------------------------------------------------------------


def test_the_tenant_is_required():
    """There is no all-tenants mode: the tenant is a required argument."""
    with pytest.raises(SystemExit) as excinfo:
        tool.main(["--dry-run"])
    assert excinfo.value.code == 2


def test_the_tenant_must_be_a_uuid():
    with pytest.raises(SystemExit) as excinfo:
        tool.main(["--tenant", "not-a-uuid"])
    assert excinfo.value.code == 2


def test_a_mutation_without_the_confirmation_is_refused(session, tenant, monkeypatch):
    """``--apply`` without the second argument writes nothing."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 3)

    def _explode(*args, **kwargs):
        raise AssertionError("a refused command must not open a database session")

    monkeypatch.setattr(tool, "_default_session_factory", _explode)

    with pytest.raises(SystemExit) as excinfo:
        tool.main(["--tenant", str(tenant_id), "--apply"])
    assert excinfo.value.code == 2
    assert _typed_null_rows(session, tenant_id, profile.profile_id) == 3


def test_a_mutation_with_a_mismatched_confirmation_is_refused(
    session, tenant, monkeypatch
):
    """The confirmation must be exactly the tenant UUID."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 3)
    other = uuid4()

    def _explode(*args, **kwargs):
        raise AssertionError("a refused command must not open a database session")

    monkeypatch.setattr(tool, "_default_session_factory", _explode)

    with pytest.raises(SystemExit) as excinfo:
        tool.main(
            [
                "--tenant",
                str(tenant_id),
                "--apply",
                "--confirm-tenant",
                str(other),
            ]
        )
    assert excinfo.value.code == 2
    assert _typed_null_rows(session, tenant_id, profile.profile_id) == 3


def test_apply_and_dry_run_contradict_each_other():
    with pytest.raises(SystemExit) as excinfo:
        tool.main(
            [
                "--tenant",
                str(uuid4()),
                "--apply",
                "--dry-run",
                "--confirm-tenant",
                str(uuid4()),
            ]
        )
    assert excinfo.value.code == 2


def test_resume_from_and_full_retry_contradict_each_other():
    with pytest.raises(SystemExit) as excinfo:
        tool.main(
            [
                "--tenant",
                str(uuid4()),
                "--resume-from",
                "/tmp/whatever.json",
                "--full-retry",
            ]
        )
    assert excinfo.value.code == 2


# ---------------------------------------------------------------------------
# 2. The dry run
# ---------------------------------------------------------------------------


def test_the_dry_run_writes_nothing(session, tenant):
    """The default mode reports and changes nothing."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 4)

    result = tool.execute(_options(tenant_id, profile), session_factory=_recording_factory())

    assert result.exit_code == 0
    assert result.outcome == "dry_run"
    assert result.report["estimate"]["initial_typed_null_rows"] == 4
    assert result.report["remaining_typed_null_rows"] == 4
    assert result.report["batches"] == []
    assert result.report["totals"]["rows_converted"] == 0
    # Nothing was written.
    assert _typed_null_rows(session, tenant_id, profile.profile_id) == 4
    assert _converted_rows(session, tenant_id, profile.profile_id) == 0


def test_the_dry_run_does_not_call_an_embedding_provider(session, tenant, monkeypatch):
    """The conversion never contacts a provider -- not even in the dry run."""
    _forbid_the_provider(monkeypatch)

    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2)

    result = tool.execute(_options(tenant_id, profile), session_factory=_recording_factory())
    assert result.exit_code == 0


def test_the_apply_does_not_call_an_embedding_provider(session, tenant, monkeypatch):
    """The conversion never contacts a provider -- not even while writing."""
    _forbid_the_provider(monkeypatch)

    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2)

    result = tool.execute(
        _options(tenant_id, profile, apply=True), session_factory=_recording_factory()
    )
    assert result.exit_code == 0
    assert result.report["totals"]["rows_converted"] == 2


def test_the_active_profile_is_resolved_and_reported(session, tenant):
    """The complete canonical profile and its dimension are reported."""
    tenant_id, alert_id = tenant
    profile = _profile(dimensions=5)
    _seed(session, tenant_id, alert_id, profile, 1)

    result = tool.execute(_options(tenant_id, profile), session_factory=_recording_factory())

    scope = result.report["scope"]
    assert scope["profile_id"] == profile.profile_id
    assert scope["dimensions"] == 5
    assert scope["profile"]["provider"] == profile.provider
    assert scope["profile"]["model"] == profile.model
    assert scope["profile"]["prefix_policy"] == profile.prefix_policy
    assert scope["profile"]["max_input_chars"] == profile.max_input_chars


# ---------------------------------------------------------------------------
# 3. The mutation
# ---------------------------------------------------------------------------


def test_the_apply_converts_the_rows_of_the_tenant(session, tenant):
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 5)

    result = tool.execute(
        _options(tenant_id, profile, apply=True), session_factory=_recording_factory()
    )

    assert result.exit_code == 0
    assert result.outcome == "complete"
    assert result.report["totals"]["rows_converted"] == 5
    assert result.report["remaining_typed_null_rows"] == 0
    assert result.report["tenant_fully_converted"] is True
    assert _converted_rows(session, tenant_id, profile.profile_id) == 5
    assert _typed_null_rows(session, tenant_id, profile.profile_id) == 0


def test_the_conversion_preserves_the_stored_jsonb_vector(session, tenant):
    """The typed column is a second representation, never a replacement."""
    from sqlalchemy import text

    tenant_id, alert_id = tenant
    profile = _profile()
    row_id = _insert_row(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        raw_jsonb=_vector(profile.dimensions),
    )

    tool.execute(
        _options(tenant_id, profile, apply=True), session_factory=_recording_factory()
    )

    row = session.execute(
        text(
            """
            SELECT e.vector::text, e.embedding_v::text, e.model_name
              FROM alert_embeddings e WHERE e.id = :id
            """
        ),
        {"id": str(row_id)},
    ).fetchone()
    assert row[0] is not None
    assert row[1] is not None
    assert row[2] == profile.profile_id


def test_the_run_is_fenced_to_its_tenant(session, tenant):
    """Another tenant's rows are never selected nor written."""
    tenant_id, alert_id = tenant
    other_id = uuid4()
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2)

    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.tenant import Tenant

    session.add(Tenant(id=other_id, name=f"other-{other_id.hex[:8]}"))
    session.flush()
    other_alert = NormalizedAlert(
        id=uuid4(),
        tenant_id=other_id,
        fingerprint=f"fp-{uuid4().hex[:8]}",
        time_bucket="2026-12-01T10:00:00Z",
        source="siem",
        title="another tenant's alert",
        description="",
        severity="high",
        status="NORMALIZED",
        detected_at=datetime.now(UTC),
        normalized_payload={},
        lifecycle_state="new",
        tags=[],
    )
    session.add(other_alert)
    session.commit()
    try:
        _seed(session, other_id, other_alert.id, profile, 3)

        result = tool.execute(
            _options(tenant_id, profile, apply=True),
            session_factory=_recording_factory(),
        )

        assert result.exit_code == 0
        assert result.report["totals"]["rows_converted"] == 2
        # The other tenant is untouched.
        assert _typed_null_rows(session, other_id, profile.profile_id) == 3
        assert _converted_rows(session, other_id, profile.profile_id) == 0
    finally:
        from app.db.models.alert_embedding import AlertEmbedding

        session.query(AlertEmbedding).filter(AlertEmbedding.tenant_id == other_id).delete()
        session.query(NormalizedAlert).filter(NormalizedAlert.tenant_id == other_id).delete()
        session.query(Tenant).filter(Tenant.id == other_id).delete()
        session.commit()


def test_the_run_is_fenced_to_the_active_profile(session, tenant):
    """A row of another vector space is not converted."""
    tenant_id, alert_id = tenant
    profile = _profile()
    other_profile = _profile(dimensions=3, model="other-model")
    _seed(session, tenant_id, alert_id, profile, 2)
    _seed(session, tenant_id, alert_id, other_profile, 3, model_name=other_profile.profile_id)

    result = tool.execute(
        _options(tenant_id, profile, apply=True), session_factory=_recording_factory()
    )

    assert result.exit_code == 0
    assert result.report["totals"]["rows_converted"] == 2
    assert _typed_null_rows(session, tenant_id, other_profile.profile_id) == 3


# ---------------------------------------------------------------------------
# 4. The transactions
# ---------------------------------------------------------------------------


def test_every_batch_has_its_own_session_that_is_committed_and_closed(session, tenant):
    """One session per batch; commit, then close, then the next batch."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 5)

    factory = _recording_factory()
    result = tool.execute(
        _options(tenant_id, profile, apply=True, batch_size=2),
        session_factory=factory,
    )

    assert result.exit_code == 0
    assert result.report["totals"]["batches"] == 3

    timeline = factory.timeline
    # The sessions never overlap: a session is closed before the next one
    # is opened.
    assert timeline.count("open") == timeline.count("close")
    for index, entry in enumerate(timeline):
        if entry == "open":
            assert timeline[index + 1] != "open"
    # Every batch session is committed and then closed.
    assert timeline.count("commit") == 3
    for index, entry in enumerate(timeline):
        if entry == "commit":
            assert timeline[index + 1] == "close"


def test_a_failed_batch_is_rolled_back_and_stops_the_run(session, tenant, monkeypatch):
    """An unexpected transaction failure rolls the batch back and stops."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 6)

    import app.services.vector_backfill as service

    original = service.backfill_batch
    calls = {"count": 0}

    def _explode_on_the_second_batch(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("the database went away")
        return original(*args, **kwargs)

    monkeypatch.setattr(tool, "backfill_batch", _explode_on_the_second_batch)

    factory = _recording_factory()
    result = tool.execute(
        _options(tenant_id, profile, apply=True, batch_size=2),
        session_factory=factory,
    )

    assert result.exit_code == 1
    assert result.outcome == "failed"
    assert result.report["stop_reason"] == "transaction_error"
    assert "the database went away" in result.report["error"]
    # The batch that failed was rolled back; the one before it was
    # committed.  The rows of the failed batch are still typed-NULL.
    assert factory.timeline.count("rollback") == 1
    assert factory.timeline.count("commit") == 1
    assert _typed_null_rows(session, tenant_id, profile.profile_id) == 4
    # A failed run never claims success.
    assert result.report["tenant_fully_converted"] is False
    assert result.report["remaining_typed_null_rows"] == 4


def test_the_report_of_a_failed_run_holds_the_checkpoint_of_the_committed_batches(
    session, tenant, tmp_path, monkeypatch
):
    """The report is written after every batch, so a crash keeps it."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 6)
    report_path = tmp_path / "report.json"

    import app.services.vector_backfill as service

    original = service.backfill_batch
    calls = {"count": 0}

    def _explode_on_the_second_batch(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("the database went away")
        return original(*args, **kwargs)

    monkeypatch.setattr(tool, "backfill_batch", _explode_on_the_second_batch)

    result = tool.execute(
        _options(tenant_id, profile, apply=True, batch_size=2, report_path=report_path),
        session_factory=_recording_factory(),
    )

    assert result.exit_code == 1
    # The report on disk describes the batch that was committed, not the
    # one that was rolled back.
    document = json.loads(report_path.read_text(encoding="utf-8"))
    assert document["totals"]["batches"] == 1
    assert document["totals"]["rows_converted"] == 2
    assert document["run"]["final"] is True
    assert document["outcome"] == "failed"


# ---------------------------------------------------------------------------
# 5. The rejections, the resume and the full retry
# ---------------------------------------------------------------------------


def test_a_rejected_row_does_not_consume_a_later_batch_slot(session, tenant):
    """A malformed row is excluded from the rest of the run."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 4, malformed=2)

    result = tool.execute(
        _options(tenant_id, profile, apply=True, batch_size=2),
        session_factory=_recording_factory(),
    )

    assert result.report["totals"]["rows_examined"] == 6
    assert result.report["totals"]["rows_converted"] == 4
    assert result.report["totals"]["rows_rejected"] == 2
    # The tenant is not fully converted: two rows are broken.
    assert result.exit_code == 1
    assert result.outcome == "incomplete"
    assert result.report["remaining_typed_null_rows"] == 2
    assert len(result.report["rejections"]) == 2
    assert result.report["rejections"][0]["reason"] == "not_a_json_array"


def test_a_resume_does_not_examine_the_rows_a_previous_report_rejected(session, tenant):
    """``--resume-from`` inherits the rejection set of the previous report."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2, malformed=1)

    first = tool.execute(
        _options(tenant_id, profile, apply=True, batch_size=1),
        session_factory=_recording_factory(),
    )
    assert first.report["totals"]["rows_rejected"] == 1
    assert first.report["totals"]["rows_converted"] == 2

    rejected_ids = list(first.report["rejected_row_ids"])
    assert len(rejected_ids) == 1

    # A fresh run with the prior rejections as its exclusion set: the
    # rejected row is not examined again.
    second = tool.execute(
        _options(
            tenant_id,
            profile,
            apply=True,
            prior_rejections=tuple((UUID(row_id), "rejected") for row_id in rejected_ids),
        ),
        session_factory=_recording_factory(),
    )

    assert second.report["totals"]["rows_examined"] == 0
    assert second.report["totals"]["rows_rejected"] == 0
    assert second.report["estimate"]["initial_typed_null_rows"] == 1
    assert (
        second.report["estimate"]["initial_typed_null_rows_excluding_prior_rejections"] == 0
    )
    assert second.report["stop_reason"] == "no_convertible_rows_remain"


def test_a_full_retry_examines_the_rows_a_previous_run_rejected(session, tenant):
    """``--full-retry`` starts with no exclusion at all."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 1, malformed=1)

    first = tool.execute(
        _options(tenant_id, profile, apply=True), session_factory=_recording_factory()
    )
    assert first.report["totals"]["rows_rejected"] == 1
    assert first.report["totals"]["rows_converted"] == 1

    retry = tool.execute(
        _options(tenant_id, profile, apply=True, full_retry=True),
        session_factory=_recording_factory(),
    )

    # The rejected row is examined again.
    assert retry.report["estimate"]["initial_typed_null_rows"] == 1
    assert retry.report["totals"]["rows_examined"] == 1
    assert retry.report["totals"]["rows_rejected"] == 1
    assert retry.report["totals"]["rows_converted"] == 0


def test_a_full_retry_converts_a_row_whose_data_was_repaired(session, tenant):
    """The repaired row is converted by the full retry."""
    from sqlalchemy import text

    tenant_id, alert_id = tenant
    profile = _profile()
    broken = _insert_row(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=profile.profile_id,
        raw_jsonb="not-an-array",
    )

    first = tool.execute(
        _options(tenant_id, profile, apply=True), session_factory=_recording_factory()
    )
    assert first.report["totals"]["rows_rejected"] == 1

    # The stored value is repaired.
    session.execute(
        text("UPDATE alert_embeddings SET vector = CAST(:v AS jsonb) WHERE id = :id"),
        {"v": json.dumps(_vector(profile.dimensions)), "id": str(broken)},
    )
    session.commit()

    retry = tool.execute(
        _options(tenant_id, profile, apply=True, full_retry=True),
        session_factory=_recording_factory(),
    )

    assert retry.report["totals"]["rows_converted"] == 1
    assert retry.report["totals"]["rows_rejected"] == 0
    assert retry.report["remaining_typed_null_rows"] == 0
    assert retry.exit_code == 0


def test_a_resume_reads_the_rejections_of_the_report_on_disk(session, tenant, tmp_path):
    """The report file is what a resume reads: it is the hand-over."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 1, malformed=1)
    report_path = tmp_path / "report.json"

    tool.execute(
        _options(tenant_id, profile, apply=True, report_path=report_path),
        session_factory=_recording_factory(),
    )

    prior = tool._load_resume_rejections(
        report_path,
        tenant_id=tenant_id,
        profile_id=profile.profile_id,
    )
    assert len(prior) == 1

    # The resumed run does not examine the rejected row again.
    resumed = tool.execute(
        _options(
            tenant_id,
            profile,
            apply=True,
            resume_from=report_path,
            prior_rejections=prior,
        ),
        session_factory=_recording_factory(),
    )
    assert resumed.report["totals"]["rows_examined"] == 0
    assert resumed.report["estimate"]["initial_typed_null_rows"] == 1
    assert (
        resumed.report["estimate"]["initial_typed_null_rows_excluding_prior_rejections"] == 0
    )


def test_a_run_that_cannot_write_its_report_stops(session, tenant, tmp_path, monkeypatch):
    """The report is the operator's evidence: a run that cannot write it stops."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 4)
    report_path = tmp_path / "report.json"

    def _explode(*args, **kwargs):
        raise OSError("the disk is full")

    monkeypatch.setattr(tool, "write_report_atomic", _explode)

    result = tool.execute(
        _options(tenant_id, profile, apply=True, batch_size=2, report_path=report_path),
        session_factory=_recording_factory(),
    )

    assert result.exit_code == 1
    assert result.outcome == "failed"
    assert result.report["stop_reason"] == "report_write_failed"
    assert "the disk is full" in result.report["error"]


def test_a_resume_report_of_another_tenant_is_refused(tmp_path):
    """A resume report is scoped: it is never applied to another tenant."""
    report_path = tmp_path / "other.json"
    report_path.write_text(
        json.dumps(
            {
                "schema_version": tool.REPORT_SCHEMA_VERSION,
                "scope": {
                    "tenant_id": str(uuid4()),
                    "profile_id": "ollama:some-model:768:none:8000",
                },
                "rejections": [],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(tool.UsageError):
        tool._load_resume_rejections(
            report_path,
            tenant_id=uuid4(),
            profile_id="ollama:some-model:768:none:8000",
        )


def test_a_resume_report_of_another_profile_is_refused(tmp_path):
    report_path = tmp_path / "other-profile.json"
    report_path.write_text(
        json.dumps(
            {
                "schema_version": tool.REPORT_SCHEMA_VERSION,
                "scope": {
                    "tenant_id": str(uuid4()),
                    "profile_id": "ollama:some-model:768:none:8000",
                },
                "rejections": [],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(tool.UsageError):
        tool._load_resume_rejections(
            report_path,
            tenant_id=uuid4(),
            profile_id="ollama:another-model:768:none:8000",
        )


def test_a_damaged_resume_report_is_refused(tmp_path):
    report_path = tmp_path / "broken.json"
    report_path.write_text("{not json", encoding="utf-8")
    with pytest.raises(tool.UsageError):
        tool._load_resume_rejections(
            report_path, tenant_id=uuid4(), profile_id="ollama:x:1:none:2"
        )


# ---------------------------------------------------------------------------
# 6. The bound and the stall
# ---------------------------------------------------------------------------


def test_the_limit_bounds_the_rows_the_run_examines(session, tenant):
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 10)

    result = tool.execute(
        _options(tenant_id, profile, apply=True, limit=4, batch_size=3),
        session_factory=_recording_factory(),
    )

    assert result.exit_code == 0
    assert result.outcome == "bounded"
    assert result.report["stop_reason"] == "limit_reached"
    assert result.report["totals"]["rows_examined"] == 4
    assert result.report["totals"]["rows_converted"] == 4
    # The tenant is not converted yet, and the report says so.
    assert result.report["tenant_fully_converted"] is False
    assert result.report["remaining_typed_null_rows"] == 6
    assert result.report["requested_scope_complete"] is True


def test_a_run_whose_rows_are_all_locked_stops_and_does_not_claim_success(
    session, tenant
):
    """Every remaining row locked by another transaction is a stall."""
    from sqlalchemy import create_engine, text

    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2)

    # Another session holds the lock of every candidate row.
    locker = create_engine(os.environ["TEST_DATABASE_URL"], pool_size=2, max_overflow=2)
    try:
        with locker.connect() as connection:
            connection.execute(
                text(
                    """
                    SELECT id FROM alert_embeddings
                     WHERE tenant_id = :tenant_id AND embedding_v IS NULL
                     FOR UPDATE
                    """
                ),
                {"tenant_id": str(tenant_id)},
            )
            result = tool.execute(
                _options(tenant_id, profile, apply=True),
                session_factory=_recording_factory(),
            )
    finally:
        locker.dispose()

    assert result.exit_code == 1
    assert result.outcome == "incomplete"
    assert result.report["stop_reason"] == "no_progress_rows_locked"
    assert result.report["totals"]["rows_converted"] == 0
    assert result.report["tenant_fully_converted"] is False
    assert result.report["remaining_typed_null_rows"] == 2


# ---------------------------------------------------------------------------
# 7. The report
# ---------------------------------------------------------------------------


def test_the_report_is_written_atomically(session, tenant, tmp_path):
    """The report replaces the previous one; no temporary file is left."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2)

    report_path = tmp_path / "nested" / "report.json"
    result = tool.execute(
        _options(tenant_id, profile, apply=True, report_path=report_path),
        session_factory=_recording_factory(),
    )

    assert result.exit_code == 0
    assert report_path.exists()
    document = json.loads(report_path.read_text(encoding="utf-8"))
    assert document["schema_version"] == tool.REPORT_SCHEMA_VERSION
    assert document["tool"] == tool.TOOL_NAME
    assert document["run"]["final"] is True
    assert document["scope"]["tenant_id"] == str(tenant_id)
    assert document["totals"]["rows_converted"] == 2
    assert document["remaining_typed_null_rows"] == 0
    # Nothing but the report is left in the directory.
    assert sorted(p.name for p in report_path.parent.iterdir()) == ["report.json"]


def test_the_report_is_replaced_not_appended(session, tenant, tmp_path):
    """A second run replaces the document; it never grows it."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2)
    report_path = tmp_path / "report.json"

    tool.execute(
        _options(tenant_id, profile, apply=True, report_path=report_path),
        session_factory=_recording_factory(),
    )
    first_size = report_path.stat().st_size

    tool.execute(
        _options(tenant_id, profile, apply=True, report_path=report_path),
        session_factory=_recording_factory(),
    )
    second_size = report_path.stat().st_size

    assert second_size <= first_size * 1.5
    document = json.loads(report_path.read_text(encoding="utf-8"))
    assert document["totals"]["rows_converted"] == 0


def test_the_report_carries_the_run_metadata_and_the_totals(session, tenant, tmp_path):
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 3, malformed=1)
    report_path = tmp_path / "report.json"

    result = tool.execute(
        _options(tenant_id, profile, apply=True, batch_size=2, report_path=report_path),
        session_factory=_recording_factory(),
    )

    document = json.loads(report_path.read_text(encoding="utf-8"))
    run = document["run"]
    assert run["run_id"]
    assert run["mode"] == "apply"
    assert run["started_at"].endswith("Z")
    assert run["finished_at"].endswith("Z")
    assert run["duration_seconds"] is not None
    assert run["host"]
    # The database target is redacted: no secret.
    assert document["run"]["database_target"]
    assert "://" in document["run"]["database_target"]

    totals = document["totals"]
    assert totals["rows_examined"] == 4
    assert totals["rows_converted"] == 3
    assert totals["rows_rejected"] == 1
    assert totals["rows_conflicted"] == 0
    assert document["estimate"]["initial_typed_null_rows"] == 4
    assert len(document["batches"]) == 2
    assert document["batches"][0]["planned"] == 2
    assert result.report["rejections"][0]["reason"] == "not_a_json_array"


def test_the_report_never_carries_vector_contents(session, tenant, tmp_path):
    """The rejection entries carry no value of the stored vector."""
    tenant_id, alert_id = tenant
    profile = _profile(dimensions=4)
    _seed(session, tenant_id, alert_id, profile, 1, malformed=1)
    report_path = tmp_path / "report.json"

    tool.execute(
        _options(tenant_id, profile, apply=True, report_path=report_path),
        session_factory=_recording_factory(),
    )

    raw = report_path.read_text(encoding="utf-8")
    document = json.loads(raw)
    assert document["rejections"]
    for entry in document["rejections"]:
        assert entry["alert_embeddings_id"]
        assert entry["reason"]
        # A stored value never appears in the report.
        assert "0.5" not in json.dumps(entry)
        assert "[0.5" not in raw


def test_the_detail_of_a_failed_conversion_is_withheld():
    """The database's error message can quote the stored text."""
    from app.services.vector_backfill import BackfillRejection

    rejection = BackfillRejection(
        alert_embeddings_id=uuid4(),
        tenant_id=uuid4(),
        alert_id=uuid4(),
        model_name="ollama:m:3:none:8000",
        reason=tool.REASON_CONVERSION_FAILED,
        detail='invalid input syntax for type vector: "[0.5, 0.6, 0.7]"',
    )
    detail, redacted = tool._safe_detail(rejection)
    assert detail is None
    assert redacted is True


def test_the_detail_of_a_safe_reason_is_published():
    from app.services.vector_backfill import BackfillRejection

    rejection = BackfillRejection(
        alert_embeddings_id=uuid4(),
        tenant_id=uuid4(),
        alert_id=uuid4(),
        model_name="ollama:m:3:none:8000",
        reason=tool.REASON_DIMENSION_MISMATCH,
        detail="the vector has 2 components but the profile declares 3",
    )
    detail, redacted = tool._safe_detail(rejection)
    assert detail == "the vector has 2 components but the profile declares 3"
    assert redacted is False


def test_the_report_never_carries_a_credential(session, tenant, tmp_path):
    """The database target of the report is the redacted one."""
    from sqlalchemy.engine import make_url

    from app.core.config import get_settings

    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 1)
    report_path = tmp_path / "report.json"

    tool.execute(
        _options(tenant_id, profile, apply=True, report_path=report_path),
        session_factory=_recording_factory(),
    )

    raw = report_path.read_text(encoding="utf-8")
    url = tool._redacted_database_target()
    assert url is not None
    assert "://" in url
    # The password of the configured URL is not in the report.
    password = make_url(get_settings().database_url_sync).password
    if password:
        assert password not in raw


# ---------------------------------------------------------------------------
# 8. The command as the operator runs it
# ---------------------------------------------------------------------------


def test_the_command_runs_end_to_end(session, tenant, tmp_path):
    """The command as it is invoked: a dry run, then a bounded apply.

    The command is scoped to the profile the deployment is configured
    with, so the rows are seeded under exactly that profile.
    """
    tenant_id, alert_id = tenant
    profile = _active_profile()
    _seed(session, tenant_id, alert_id, profile, 3)
    report_path = tmp_path / "report.json"

    dry = tool.main(["--tenant", str(tenant_id)])
    assert dry == 0
    assert _typed_null_rows(session, tenant_id, profile.profile_id) == 3

    applied = tool.main(
        [
            "--tenant",
            str(tenant_id),
            "--apply",
            "--confirm-tenant",
            str(tenant_id),
            "--limit",
            "2",
            "--report",
            str(report_path),
        ]
    )
    assert applied == 0
    assert report_path.exists()
    document = json.loads(report_path.read_text(encoding="utf-8"))
    assert document["scope"]["profile_id"] == profile.profile_id
    assert document["totals"]["rows_converted"] == 2
    assert _converted_rows(session, tenant_id, profile.profile_id) == 2
    assert _typed_null_rows(session, tenant_id, profile.profile_id) == 1
