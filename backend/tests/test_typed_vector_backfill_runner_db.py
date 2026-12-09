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
import stat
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


def _seed_many_malformed(session, tenant_id, profile, count):
    """Seed ``count`` malformed rows in bulk.

    The fixture that crosses the 1 000-entry cap needs a thousand
    broken rows, and a thousand single-row transactions would make the
    test slow for no reason.  Every row gets its own alert, because
    ``alert_embeddings.alert_id`` is unique.
    """
    from sqlalchemy import text

    from app.db.models.normalized_alert import NormalizedAlert

    alert_ids = []
    for _ in range(count):
        alert = NormalizedAlert(
            id=uuid4(),
            tenant_id=tenant_id,
            fingerprint=f"fp-{uuid4().hex[:8]}",
            time_bucket="2026-12-01T10:00:00Z",
            source="siem",
            title="a broken alert",
            description=None,
            severity="low",
            status="NORMALIZED",
            detected_at=datetime.now(UTC),
            normalized_payload={},
            lifecycle_state="new",
            tags=[],
        )
        session.add(alert)
        alert_ids.append(alert.id)
    session.flush()

    session.execute(
        text(
            """
            INSERT INTO alert_embeddings
                (id, alert_id, tenant_id, model_name, vector, text_source, embedding_v)
            VALUES (:id, :alert_id, :tenant_id, :model_name, CAST(:v AS jsonb),
                    'alert_summary', NULL)
            """
        ),
        [
            {
                "id": str(uuid4()),
                "alert_id": str(alert_id),
                "tenant_id": str(tenant_id),
                "model_name": profile.profile_id,
                "v": json.dumps("not-an-array"),
            }
            for alert_id in alert_ids
        ],
    )
    session.commit()
    return alert_ids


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


def _apply_options(tenant_id, profile, tmp_path, **overrides):
    """The options of an apply run.

    Every apply run of this suite writes its report: the tool refuses an
    apply run without a report path, because the report is the
    per-batch checkpoint of the run.  The helper therefore always gives
    one -- a per-test path, so no two tests share a report.
    """
    overrides.setdefault("report_path", tmp_path / "report.json")
    return _options(tenant_id, profile, apply=True, **overrides)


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


def test_the_apply_does_not_call_an_embedding_provider(session, tenant, monkeypatch, tmp_path):
    """The conversion never contacts a provider -- not even while writing."""
    _forbid_the_provider(monkeypatch)

    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2)

    result = tool.execute(
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
        ), session_factory=_recording_factory()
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


def test_the_apply_converts_the_rows_of_the_tenant(session, tenant, tmp_path):
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 5)

    result = tool.execute(
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
        ), session_factory=_recording_factory()
    )

    assert result.exit_code == 0
    assert result.outcome == "complete"
    assert result.report["totals"]["rows_converted"] == 5
    assert result.report["remaining_typed_null_rows"] == 0
    assert result.report["tenant_fully_converted"] is True
    assert _converted_rows(session, tenant_id, profile.profile_id) == 5
    assert _typed_null_rows(session, tenant_id, profile.profile_id) == 0


def test_the_conversion_preserves_the_stored_jsonb_vector(session, tenant, tmp_path):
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
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
        ), session_factory=_recording_factory()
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


def test_the_run_is_fenced_to_its_tenant(session, tenant, tmp_path):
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
            _apply_options(
                tenant_id,
                profile,
                tmp_path,
            ),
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


def test_the_run_is_fenced_to_the_active_profile(session, tenant, tmp_path):
    """A row of another vector space is not converted."""
    tenant_id, alert_id = tenant
    profile = _profile()
    other_profile = _profile(dimensions=3, model="other-model")
    _seed(session, tenant_id, alert_id, profile, 2)
    _seed(session, tenant_id, alert_id, other_profile, 3, model_name=other_profile.profile_id)

    result = tool.execute(
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
        ), session_factory=_recording_factory()
    )

    assert result.exit_code == 0
    assert result.report["totals"]["rows_converted"] == 2
    assert _typed_null_rows(session, tenant_id, other_profile.profile_id) == 3


# ---------------------------------------------------------------------------
# 4. The transactions
# ---------------------------------------------------------------------------


def test_every_batch_has_its_own_session_that_is_committed_and_closed(session, tenant, tmp_path):
    """One session per batch; commit, then close, then the next batch."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 5)

    factory = _recording_factory()
    result = tool.execute(
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
            batch_size=2,
        ),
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


def test_a_failed_batch_is_rolled_back_and_stops_the_run(session, tenant, monkeypatch, tmp_path):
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
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
            batch_size=2,
        ),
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


def test_a_rejected_row_does_not_consume_a_later_batch_slot(session, tenant, tmp_path):
    """A malformed row is excluded from the rest of the run."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 4, malformed=2)

    result = tool.execute(
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
            batch_size=2,
        ),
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


def test_a_resume_does_not_examine_the_rows_a_previous_report_rejected(session, tenant, tmp_path):
    """``--resume-from`` inherits the rejection set of the previous report."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2, malformed=1)

    first = tool.execute(
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
            batch_size=1,
        ),
        session_factory=_recording_factory(),
    )
    assert first.report["totals"]["rows_rejected"] == 1
    assert first.report["totals"]["rows_converted"] == 2

    rejected_ids = list(first.report["rejected_row_ids"])
    assert len(rejected_ids) == 1

    # A fresh run with the prior rejections as its exclusion set: the
    # rejected row is not examined again.
    second = tool.execute(
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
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


def test_a_full_retry_examines_the_rows_a_previous_run_rejected(session, tenant, tmp_path):
    """``--full-retry`` starts with no exclusion at all."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 1, malformed=1)

    first = tool.execute(
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
        ), session_factory=_recording_factory()
    )
    assert first.report["totals"]["rows_rejected"] == 1
    assert first.report["totals"]["rows_converted"] == 1

    retry = tool.execute(
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
            full_retry=True,
        ),
        session_factory=_recording_factory(),
    )

    # The rejected row is examined again.
    assert retry.report["estimate"]["initial_typed_null_rows"] == 1
    assert retry.report["totals"]["rows_examined"] == 1
    assert retry.report["totals"]["rows_rejected"] == 1
    assert retry.report["totals"]["rows_converted"] == 0


def test_a_full_retry_converts_a_row_whose_data_was_repaired(session, tenant, tmp_path):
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
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
        ), session_factory=_recording_factory()
    )
    assert first.report["totals"]["rows_rejected"] == 1

    # The stored value is repaired.
    session.execute(
        text("UPDATE alert_embeddings SET vector = CAST(:v AS jsonb) WHERE id = :id"),
        {"v": json.dumps(_vector(profile.dimensions)), "id": str(broken)},
    )
    session.commit()

    retry = tool.execute(
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
            full_retry=True,
        ),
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
            report_path=tmp_path / "resumed.json",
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
    _complete_checkpoint(
        report_path,
        uuid4(),
        "ollama:some-model:768:none:8000",
    )
    with pytest.raises(tool.UsageError):
        tool._load_resume_rejections(
            report_path,
            tenant_id=uuid4(),
            profile_id="ollama:some-model:768:none:8000",
        )


def test_a_resume_report_of_another_profile_is_refused(tmp_path):
    report_path = tmp_path / "other-profile.json"
    _complete_checkpoint(
        report_path,
        uuid4(),
        "ollama:some-model:768:none:8000",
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


def test_the_limit_bounds_the_rows_the_run_examines(session, tenant, tmp_path):
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 10)

    result = tool.execute(
        _apply_options(
            tenant_id,
            profile,
            tmp_path,
            limit=4,
            batch_size=3,
        ),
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
, tmp_path):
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
                _apply_options(
                    tenant_id,
                    profile,
                    tmp_path,
                ),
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


# ---------------------------------------------------------------------------
# The durability of the report write
# ---------------------------------------------------------------------------


def _fsync_spy(monkeypatch):
    """Record every ``fsync``, and *what* it was given.

    The file's contents and the directory entry are two different
    objects, and the writer syncs both.  A spy that only counted the
    calls could not tell them apart -- and a test that patched
    ``os.fsync`` outright would fail the *file* sync instead of the
    directory one.  The kind is therefore captured at call time, while
    the descriptor is still open.
    """
    calls: list[str] = []
    real_fsync = os.fsync

    def _spy(fd):
        try:
            mode = os.fstat(fd).st_mode
        except OSError:  # pragma: no cover - the descriptor is valid
            mode = 0
        calls.append("directory" if stat.S_ISDIR(mode) else "file")
        return real_fsync(fd)

    monkeypatch.setattr(tool.os, "fsync", _spy)
    return calls


def test_a_successful_report_write_syncs_the_file_and_the_directory(
    tmp_path, monkeypatch
):
    """The durability guarantee is made of two separate syncs.

    The *contents* of the report are made durable by the file's own
    ``fsync``; the *name* of the report is made durable by the
    directory's ``fsync``.  Only the second one makes the replacement
    survive a crash of the machine, so both have to happen.
    """
    calls = _fsync_spy(monkeypatch)
    report_path = tmp_path / "report.json"

    tool.write_report_atomic(report_path, {"hello": "world"})

    assert "file" in calls, f"the file itself was not fsync-ed: {calls}"
    assert "directory" in calls, f"the directory was not fsync-ed: {calls}"


def test_a_directory_that_cannot_be_opened_is_surfaced(tmp_path, monkeypatch):
    """A directory that cannot be opened for the sync is not a success."""
    real_open = os.open
    directory = os.fspath(tmp_path)

    def _open(path, flags, *args, **kwargs):
        if os.fspath(path) == directory:
            raise OSError("the directory is gone")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(tool.os, "open", _open)

    with pytest.raises(tool.ReportDurabilityError) as excinfo:
        tool.write_report_atomic(tmp_path / "report.json", {"hello": "world"})

    message = str(excinfo.value)
    assert "was replaced" in message
    assert "could not be opened" in message
    assert "durability" in message


def test_a_directory_fsync_that_fails_is_surfaced(tmp_path, monkeypatch):
    """A failing directory ``fsync`` is not a success either."""
    real_fsync = os.fsync

    def _fsync(fd):
        try:
            mode = os.fstat(fd).st_mode
        except OSError:  # pragma: no cover - the descriptor is valid
            mode = 0
        if stat.S_ISDIR(mode):
            raise OSError("the device is full")
        return real_fsync(fd)

    monkeypatch.setattr(tool.os, "fsync", _fsync)

    with pytest.raises(tool.ReportDurabilityError) as excinfo:
        tool.write_report_atomic(tmp_path / "report.json", {"hello": "world"})

    message = str(excinfo.value)
    assert "was replaced" in message
    assert "could not be fsync-ed" in message
    assert "durability" in message


def test_the_writer_never_reports_success_when_the_durability_is_unconfirmed(
    tmp_path, monkeypatch
):
    """The failure is honest about what did and did not happen.

    The atomic replacement had already happened when the directory sync
    failed, so the report **is** on disk.  The error must not claim that
    the report is absent, and it must not claim that the replacement
    was rolled back: neither is true.
    """
    real_fsync = os.fsync

    def _fsync(fd):
        try:
            mode = os.fstat(fd).st_mode
        except OSError:  # pragma: no cover - the descriptor is valid
            mode = 0
        if stat.S_ISDIR(mode):
            raise OSError("the device is full")
        return real_fsync(fd)

    monkeypatch.setattr(tool.os, "fsync", _fsync)

    report_path = tmp_path / "report.json"
    with pytest.raises(tool.ReportDurabilityError) as excinfo:
        tool.write_report_atomic(report_path, {"hello": "world"})

    # The replacement happened: the file is there.
    assert report_path.exists()
    assert json.loads(report_path.read_text(encoding="utf-8")) == {"hello": "world"}

    message = str(excinfo.value)
    assert "was replaced" in message
    for forbidden in ("rolled back", "is absent", "was not written", "no report"):
        assert forbidden not in message.lower(), (
            f"the message must not claim {forbidden!r}: {message}"
        )


def test_the_atomic_replacement_survives_the_durability_check(
    tmp_path, monkeypatch
):
    """The replacement itself is untouched by the new failure behaviour.

    The temporary file is still created in the target directory, the
    replacement is still atomic, and no temporary file is left behind.
    """
    real_open = os.open
    seen: list[str] = []

    def _open(path, flags, *args, **kwargs):
        seen.append(os.fspath(path))
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(tool.os, "open", _open)

    report_path = tmp_path / "nested" / "report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    tool.write_report_atomic(report_path, {"hello": "world"})

    # The temporary file was created in the same directory as the report.
    # The spy also saw the directory itself, opened for the sync -- that
    # one is not the temporary file.
    directory = os.fspath(report_path.parent)
    temporary = [
        p for p in seen if p != directory and os.path.dirname(p) == directory
    ]
    assert temporary, f"the temporary file was not created in the target directory: {seen}"

    # The report is in place, and nothing else is left in the directory.
    assert report_path.exists()
    assert sorted(p.name for p in report_path.parent.iterdir()) == ["report.json"]


def test_a_run_whose_directory_sync_fails_records_the_failure_honestly(
    session, tenant, tmp_path, monkeypatch
):
    """The run records the failure without pretending the checkpoint was durable.

    The batch that was already committed is committed: nothing is rolled
    back.  What the report says is that the checkpoint could not be
    confirmed durable -- not that it is missing, and not that the batch
    was undone.
    """
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 4)
    report_path = tmp_path / "report.json"

    real_fsync = os.fsync

    def _fsync(fd):
        try:
            mode = os.fstat(fd).st_mode
        except OSError:  # pragma: no cover - the descriptor is valid
            mode = 0
        if stat.S_ISDIR(mode):
            raise OSError("the device is full")
        return real_fsync(fd)

    monkeypatch.setattr(tool.os, "fsync", _fsync)

    result = tool.execute(
        _options(tenant_id, profile, apply=True, batch_size=2, report_path=report_path),
        session_factory=_recording_factory(),
    )

    assert result.exit_code == 1
    assert result.outcome == "failed"
    assert result.report["stop_reason"] == "report_write_failed"
    assert "durability" in result.report["error"]
    assert "the device is full" in result.report["error"]
    for forbidden in ("rolled back", "is absent", "was not written"):
        assert forbidden not in result.report["error"].lower()


def test_a_dry_run_whose_directory_sync_fails_does_not_raise(
    session, tenant, tmp_path, monkeypatch
):
    """A dry run handles a failed checkpoint the way an apply run does.

    A dry run may be given an explicit report path, and then it writes
    a checkpoint like an apply run does -- with the same atomic
    replacement and the same directory sync.  The directory sync can
    therefore fail after the replacement, and the failure must be
    *reported*, not raised: an operator whose checkpoint failed to
    become durable deserves an error message, not a traceback.

    The report file is **present** when this happens, because the
    replacement had already happened; the failure says so, and it never
    claims the file is absent or that anything was rolled back.
    """
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2)
    report_path = tmp_path / "dry-run-report.json"

    real_fsync = os.fsync

    def _fsync(fd):
        try:
            mode = os.fstat(fd).st_mode
        except OSError:  # pragma: no cover - the descriptor is valid
            mode = 0
        if stat.S_ISDIR(mode):
            raise OSError("the device is full")
        return real_fsync(fd)

    monkeypatch.setattr(tool.os, "fsync", _fsync)

    # The exception must not escape execute().
    result = tool.execute(
        _options(tenant_id, profile, report_path=report_path),
        session_factory=_recording_factory(),
    )

    # A deliberate, non-zero result -- not a silent success.
    assert result.exit_code == tool.EXIT_INCOMPLETE
    assert result.exit_code != 0
    assert result.outcome == "failed"
    assert result.report["stop_reason"] == "report_write_failed"

    # The message says the report was replaced and that its durability
    # could not be confirmed -- not that it is missing.
    error = result.report["error"]
    assert "durability" in error
    assert "the device is full" in error
    for forbidden in ("rolled back", "is absent", "was not written", "no report"):
        assert forbidden not in error.lower()

    # The replacement had already happened, so the file is there.
    assert report_path.exists()
    assert json.loads(report_path.read_text(encoding="utf-8"))["tool"] == tool.TOOL_NAME


def test_the_command_reports_a_dry_run_checkpoint_failure_without_a_traceback(
    session, tenant, tmp_path, monkeypatch, capsys
):
    """The command itself exits non-zero and prints an error, not a traceback."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2)
    report_path = tmp_path / "dry-run-report.json"

    real_fsync = os.fsync

    def _fsync(fd):
        try:
            mode = os.fstat(fd).st_mode
        except OSError:  # pragma: no cover - the descriptor is valid
            mode = 0
        if stat.S_ISDIR(mode):
            raise OSError("the device is full")
        return real_fsync(fd)

    monkeypatch.setattr(tool.os, "fsync", _fsync)

    exit_code = tool.main(
        [
            "--tenant",
            str(tenant_id),
            "--report",
            str(report_path),
        ]
    )

    captured = capsys.readouterr()

    assert exit_code != 0
    assert exit_code == tool.EXIT_INCOMPLETE
    assert "Traceback" not in captured.err
    assert "Traceback" not in captured.out
    assert "ReportDurabilityError" not in captured.err
    # The operator gets an actionable message.
    assert "durability" in captured.err
    assert "the device is full" in captured.err
    assert report_path.exists()


def test_a_dry_run_that_fails_twice_reports_both_failures(
    session, tenant, tmp_path, monkeypatch
):
    """A failure that precedes the checkpoint failure is not lost.

    The dry run reads the readiness before it writes its checkpoint.  If
    the readiness cannot be read *and* the checkpoint cannot be made
    durable, the operator has to be told about **both**: the first
    failure says what could not be read, the second says that the
    evidence of the run could not be persisted.
    """
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2)
    report_path = tmp_path / "dry-run-report.json"

    real_fsync = os.fsync

    def _fsync(fd):
        try:
            mode = os.fstat(fd).st_mode
        except OSError:  # pragma: no cover - the descriptor is valid
            mode = 0
        if stat.S_ISDIR(mode):
            raise OSError("the device is full")
        return real_fsync(fd)

    monkeypatch.setattr(tool.os, "fsync", _fsync)

    def _broken_readiness(*args, **kwargs):
        raise RuntimeError("the aggregate query exploded")

    monkeypatch.setattr(tool, "_read_readiness", _broken_readiness)

    result = tool.execute(
        _options(tenant_id, profile, report_path=report_path),
        session_factory=_recording_factory(),
    )

    assert result.exit_code == tool.EXIT_INCOMPLETE
    assert result.outcome == "failed"
    assert result.report["stop_reason"] == "report_write_failed"

    error = result.report["error"]
    # The earlier failure is preserved ...
    assert "the aggregate query exploded" in error
    assert "the readiness could not be read" in error
    # ... and so is the later one.
    assert "the report write failed" in error
    assert "durability" in error
    for forbidden in ("rolled back", "is absent", "was not written"):
        assert forbidden not in error.lower()


def test_a_final_checkpoint_that_fails_is_reported_even_after_a_successful_run(
    session, tenant, tmp_path, monkeypatch
):
    """The final checkpoint of a successful run is a checkpoint like any other.

    The run examined no convertible row, so it wrote no per-batch
    checkpoint: the final write is the **only** write the run makes.
    When that write fails, the failure has to be recorded -- the run may
    not keep the success it had before the write was attempted, and its
    stop reason may not name something other than the failed checkpoint.

    The write that fails is the real one: the atomic replacement happens
    and the directory sync afterwards is what cannot be confirmed.  The
    report file is therefore **present**, and the message says so -- it
    never claims the report is absent or that anything was rolled back.
    """
    tenant_id, alert_id = tenant
    profile = _profile()
    # The tenant holds no embeddings at all: the run has nothing to
    # examine, so no batch runs and no per-batch checkpoint is written.
    report_path = tmp_path / "report.json"

    real_fsync = os.fsync

    def _fsync(fd):
        try:
            mode = os.fstat(fd).st_mode
        except OSError:  # pragma: no cover - the descriptor is valid
            mode = 0
        if stat.S_ISDIR(mode):
            raise OSError("the device is full")
        return real_fsync(fd)

    monkeypatch.setattr(tool.os, "fsync", _fsync)

    try:
        result = tool.execute(
            _options(tenant_id, profile, apply=True, report_path=report_path),
            session_factory=_recording_factory(),
        )
    except BaseException as exc:  # pragma: no cover - the failure path
        pytest.fail(
            f"the failed final checkpoint escaped as {type(exc).__name__}: {exc}"
        )

    # A deliberate, non-zero result -- not a silent success.
    assert result.exit_code == tool.EXIT_INCOMPLETE
    assert result.exit_code != 0
    assert result.outcome == "failed"

    # The stop reason names the checkpoint failure, not the reason the
    # loop happened to end with.
    assert result.report["stop_reason"] == "report_write_failed"

    # The message explains the report-write / durability failure.
    error = result.report["error"]
    assert "the report" in error
    assert "durability" in error
    assert "the device is full" in error
    for forbidden in ("rolled back", "is absent", "was not written", "no report"):
        assert forbidden not in error.lower()

    # The atomic replacement had already happened, so the file is there.
    assert report_path.exists()


def test_an_earlier_failure_and_a_failed_final_checkpoint_are_both_reported(
    session, tenant, tmp_path, monkeypatch
):
    """Two failures in one run: neither of them may be lost.

    The first batch fails, and the final checkpoint fails as well.  The
    operator has to be told about **both**: the first failure says what
    went wrong in the database, the second says that the evidence of the
    run could not be persisted.  A report that names only one of the two
    hides a failure, and the hidden one is the one that would have told
    the operator that the run left nothing behind.

    The failed batch is rolled back and the run stops, so no per-batch
    checkpoint is written either: the final write is the only write, and
    it is the one that fails.
    """
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 4)
    report_path = tmp_path / "report.json"

    real_fsync = os.fsync

    def _fsync(fd):
        try:
            mode = os.fstat(fd).st_mode
        except OSError:  # pragma: no cover - the descriptor is valid
            mode = 0
        if stat.S_ISDIR(mode):
            raise OSError("the device is full")
        return real_fsync(fd)

    monkeypatch.setattr(tool.os, "fsync", _fsync)

    def _explode_on_the_first_batch(*args, **kwargs):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(tool, "backfill_batch", _explode_on_the_first_batch)

    result = tool.execute(
        _options(tenant_id, profile, apply=True, batch_size=2, report_path=report_path),
        session_factory=_recording_factory(),
    )

    # The run did not succeed.
    assert result.exit_code == tool.EXIT_INCOMPLETE
    assert result.exit_code != 0
    assert result.outcome == "failed"

    # The checkpoint failure is the one the run stopped on.
    assert result.report["stop_reason"] == "report_write_failed"

    error = result.report["error"]
    # The original transaction failure is preserved ...
    assert "the database went away" in error
    assert "RuntimeError" in error
    # ... and the checkpoint failure is reported as well.
    assert "the report write failed" in error
    assert "durability" in error
    assert "the device is full" in error
    for forbidden in ("rolled back", "is absent", "was not written", "no report"):
        assert forbidden not in error.lower()

    # The atomic replacement had already happened, so the file is there.
    assert report_path.exists()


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


# ---------------------------------------------------------------------------
# 9. The readiness of the tenant -- the Stage B decision, not a guess
# ---------------------------------------------------------------------------


def _stage_b_readiness(session, tenant_id, profile_id):
    """The readiness of the tenant, exactly as Stage B computes it.

    This is the retrieval path of the *application*: the very aggregate
    and the very decision function that ``app.api.v1.search`` and
    ``app.vector.store`` use.  The command must agree with it -- a
    second, parallel definition of "is this tenant ready" would drift
    from the one that actually serves the search.
    """
    from app.vector.exact import (
        build_readiness_statement,
        rows_to_readiness,
        select_path,
    )

    readiness = rows_to_readiness(
        session.execute(build_readiness_statement(tenant_id, profile_id)).one()
    )
    return readiness, select_path(readiness)


def test_an_empty_tenant_is_reported_as_no_matches(session, tenant, tmp_path):
    """A tenant without any embedding has nothing to match.

    It has no typed-NULL row either, so a report that infers the
    readiness from that count would call it ``sql_exact``.  Stage B
    calls it ``no_matches``: the tenant holds nothing at all.
    """
    tenant_id, _alert_id = tenant
    profile = _profile()

    result = tool.execute(
        _options(tenant_id, profile, report_path=tmp_path / "report.json"),
        session_factory=_recording_factory(),
    )

    readiness = result.report["readiness"]
    assert readiness["total_rows"] == 0
    assert readiness["profile_rows"] == 0
    assert readiness["profile_typed_null_rows"] == 0
    assert readiness["is_empty"] is True
    assert readiness["retrieval_path"] == "no_matches"
    assert result.report["tenant_fully_converted"] is False

    # Stage B agrees.
    _readiness, path = _stage_b_readiness(session, tenant_id, profile.profile_id)
    assert path.value == readiness["retrieval_path"]


def test_a_tenant_with_only_another_profile_is_reported_as_index_not_ready(
    session, tenant, tmp_path
):
    """A tenant whose embeddings all belong to another vector space.

    It has no typed-NULL row of the *active* profile either -- so a
    report that inferred the readiness from that count would call it
    ``sql_exact``.  Stage B calls it ``index_not_ready``: the index has
    to be re-indexed for this profile, not converted.
    """
    tenant_id, alert_id = tenant
    profile = _profile()
    other_profile = _profile(dimensions=4, model="other-e5")
    _seed(session, tenant_id, alert_id, other_profile, 2, model_name=other_profile.profile_id)

    result = tool.execute(
        _options(tenant_id, profile, report_path=tmp_path / "report.json"),
        session_factory=_recording_factory(),
    )

    readiness = result.report["readiness"]
    assert readiness["total_rows"] == 2
    assert readiness["profile_rows"] == 0
    assert readiness["profile_typed_null_rows"] == 0
    assert readiness["has_current_profile"] is False
    assert readiness["retrieval_path"] == "index_not_ready"
    assert result.report["tenant_fully_converted"] is False

    _readiness, path = _stage_b_readiness(session, tenant_id, profile.profile_id)
    assert path.value == readiness["retrieval_path"]


def test_a_fully_converted_tenant_is_reported_as_sql_exact(session, tenant, tmp_path):
    """The only state that is ``sql_exact``: the active profile is converted."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 3)

    result = tool.execute(
        _apply_options(tenant_id, profile, tmp_path),
        session_factory=_recording_factory(),
    )

    readiness = result.report["readiness"]
    assert readiness["total_rows"] == 3
    assert readiness["profile_rows"] == 3
    assert readiness["profile_typed_null_rows"] == 0
    assert readiness["requires_legacy_path"] is False
    assert readiness["retrieval_path"] == "sql_exact"
    assert result.report["tenant_fully_converted"] is True

    _readiness, path = _stage_b_readiness(session, tenant_id, profile.profile_id)
    assert path.value == readiness["retrieval_path"]


def test_a_tenant_with_one_unconverted_active_profile_row_is_legacy_jsonb(
    session, tenant, tmp_path
):
    """One row of the active profile without its typed vector is enough."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2, malformed=1)

    result = tool.execute(
        _apply_options(tenant_id, profile, tmp_path),
        session_factory=_recording_factory(),
    )

    readiness = result.report["readiness"]
    assert readiness["profile_rows"] == 3
    assert readiness["profile_typed_null_rows"] == 1
    assert readiness["requires_legacy_path"] is True
    assert readiness["retrieval_path"] == "legacy_jsonb"
    assert result.report["remaining_typed_null_rows"] == 1
    assert result.report["tenant_fully_converted"] is False

    _readiness, path = _stage_b_readiness(session, tenant_id, profile.profile_id)
    assert path.value == readiness["retrieval_path"]


def test_the_rows_of_other_profiles_do_not_distort_the_active_profile_readiness(
    session, tenant, tmp_path
):
    """The unread rows of another vector space do not hold the tenant back.

    They are counted in the *total*, but the readiness of the active
    profile is decided by the active-profile rows alone -- which is
    exactly what Stage B decides.
    """
    tenant_id, alert_id = tenant
    profile = _profile()
    other_profile = _profile(dimensions=4, model="other-e5")
    _seed(session, tenant_id, alert_id, profile, 2)
    _seed(session, tenant_id, alert_id, other_profile, 3, model_name=other_profile.profile_id)

    result = tool.execute(
        _apply_options(tenant_id, profile, tmp_path),
        session_factory=_recording_factory(),
    )

    readiness = result.report["readiness"]
    assert readiness["total_rows"] == 5
    assert readiness["profile_rows"] == 2
    assert readiness["profile_typed_null_rows"] == 0
    assert readiness["retrieval_path"] == "sql_exact"
    # The other profile's rows were not touched.
    assert _typed_null_rows(session, tenant_id, other_profile.profile_id) == 3

    _readiness, path = _stage_b_readiness(session, tenant_id, profile.profile_id)
    assert path.value == readiness["retrieval_path"]


def test_the_cli_and_stage_b_agree_on_every_readiness_state(session, tenant, tmp_path):
    """The same fixture, read through both paths, gives the same answer.

    The ladder walks the four states Stage B distinguishes.  At every
    step the path the command reports is the path ``select_path``
    chooses from the very same aggregate.
    """
    tenant_id, alert_id = tenant
    profile = _profile()
    other_profile = _profile(dimensions=4, model="other-e5")

    def cli_path() -> str:
        result = tool.execute(
            _options(tenant_id, profile, report_path=tmp_path / "report.json"),
            session_factory=_recording_factory(),
        )
        return result.report["readiness"]["retrieval_path"]

    def stage_b_path() -> str:
        _readiness, path = _stage_b_readiness(session, tenant_id, profile.profile_id)
        return path.value

    # 1. the tenant holds nothing at all.
    assert cli_path() == "no_matches"
    assert stage_b_path() == "no_matches"

    # 2. the tenant holds embeddings of another vector space only.
    _seed(session, tenant_id, alert_id, other_profile, 2, model_name=other_profile.profile_id)
    assert cli_path() == "index_not_ready"
    assert stage_b_path() == "index_not_ready"

    # 3. the tenant holds rows of the active profile that are not converted.
    _seed(session, tenant_id, alert_id, profile, 2)
    assert cli_path() == "legacy_jsonb"
    assert stage_b_path() == "legacy_jsonb"

    # 4. the active profile is converted: the exact SQL path may serve it.
    tool.execute(
        _apply_options(tenant_id, profile, tmp_path),
        session_factory=_recording_factory(),
    )
    assert cli_path() == "sql_exact"
    assert stage_b_path() == "sql_exact"


# ---------------------------------------------------------------------------
# 10. The resume checkpoint -- fail closed
# ---------------------------------------------------------------------------


def _write_checkpoint(path, document):
    path.write_text(json.dumps(document, indent=2, sort_keys=True), encoding="utf-8")
    return path


def _complete_checkpoint(path, tenant_id, profile_id, *, row_ids=(), **overrides):
    """A checkpoint whose exclusion inventory is complete.

    The metadata is written explicitly -- this is the shape a report of
    this tool carries, and the shape a resume is allowed to trust.
    """
    inventory = [str(row_id) for row_id in row_ids]
    document = {
        "schema_version": tool.REPORT_SCHEMA_VERSION,
        "tool": tool.TOOL_NAME,
        "scope": {"tenant_id": str(tenant_id), "profile_id": profile_id},
        "rejections": [],
        "rejected_row_ids": inventory,
        "rejected_row_ids_truncated": False,
        "resume": {
            "rejected_row_ids_complete": True,
            "rejected_row_ids_recorded": len(inventory),
            "rejected_row_ids_total": len(inventory),
            "rejections_detail_truncated": False,
            "conflicts_detail_truncated": False,
        },
    }
    document.update(overrides)
    return _write_checkpoint(path, document)


def test_a_complete_checkpoint_resumes_and_excludes_every_rejected_row(
    session, tenant, tmp_path
):
    """The hand-over: every rejected row of the first run is excluded."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2, malformed=3)
    report_path = tmp_path / "first.json"

    first = tool.execute(
        _apply_options(tenant_id, profile, tmp_path, report_path=report_path),
        session_factory=_recording_factory(),
    )
    assert first.report["totals"]["rows_rejected"] == 3
    assert len(first.report["rejected_row_ids"]) == 3

    prior = tool._load_resume_rejections(
        report_path, tenant_id=tenant_id, profile_id=profile.profile_id
    )
    assert len(prior) == 3
    assert {str(row_id) for row_id, _reason in prior} == set(
        first.report["rejected_row_ids"]
    )

    resumed = tool.execute(
        _apply_options(tenant_id, profile, tmp_path, prior_rejections=prior),
        session_factory=_recording_factory(),
    )
    assert resumed.report["totals"]["rows_examined"] == 0
    assert (
        resumed.report["estimate"]["initial_typed_null_rows_excluding_prior_rejections"]
        == 0
    )
    assert resumed.report["stop_reason"] == "no_convertible_rows_remain"


def test_a_checkpoint_with_a_truncated_rejected_id_inventory_is_refused(tmp_path):
    """A truncated inventory is refused: a resume would forget the rows."""
    tenant_id = uuid4()
    profile_id = "ollama:some-model:768:none:8000"
    path = tmp_path / "truncated.json"
    _complete_checkpoint(path, tenant_id, profile_id, row_ids=[uuid4(), uuid4()])

    document = json.loads(path.read_text(encoding="utf-8"))
    document["resume"]["rejected_row_ids_complete"] = False
    _write_checkpoint(path, document)

    with pytest.raises(tool.UsageError) as excinfo:
        tool._load_resume_rejections(
            path, tenant_id=tenant_id, profile_id=profile_id
        )
    message = str(excinfo.value)
    assert "truncated" in message
    assert "--full-retry" in message


def test_a_checkpoint_without_the_completeness_metadata_is_refused(tmp_path):
    """An unknown inventory is not a complete inventory."""
    tenant_id = uuid4()
    profile_id = "ollama:some-model:768:none:8000"
    path = tmp_path / "no-metadata.json"
    _complete_checkpoint(path, tenant_id, profile_id, row_ids=[uuid4()])

    document = json.loads(path.read_text(encoding="utf-8"))
    del document["resume"]
    _write_checkpoint(path, document)

    with pytest.raises(tool.UsageError) as excinfo:
        tool._load_resume_rejections(
            path, tenant_id=tenant_id, profile_id=profile_id
        )
    message = str(excinfo.value)
    assert "cannot be established" in message
    assert "--full-retry" in message


def test_a_checkpoint_with_inconsistent_completeness_metadata_is_refused(tmp_path):
    """Two counters that disagree mean the checkpoint cannot be trusted."""
    tenant_id = uuid4()
    profile_id = "ollama:some-model:768:none:8000"
    path = tmp_path / "inconsistent.json"
    _complete_checkpoint(path, tenant_id, profile_id, row_ids=[uuid4(), uuid4()])

    document = json.loads(path.read_text(encoding="utf-8"))
    document["resume"]["rejected_row_ids_total"] = 99
    _write_checkpoint(path, document)

    with pytest.raises(tool.UsageError) as excinfo:
        tool._load_resume_rejections(
            path, tenant_id=tenant_id, profile_id=profile_id
        )
    assert "inconsistent" in str(excinfo.value)


def test_a_checkpoint_whose_inventory_is_shorter_than_it_claims_is_refused(tmp_path):
    """The recorded counter has to match the list it describes."""
    tenant_id = uuid4()
    profile_id = "ollama:some-model:768:none:8000"
    path = tmp_path / "short.json"
    _complete_checkpoint(path, tenant_id, profile_id, row_ids=[uuid4(), uuid4()])

    document = json.loads(path.read_text(encoding="utf-8"))
    document["rejected_row_ids"] = document["rejected_row_ids"][:1]
    _write_checkpoint(path, document)

    with pytest.raises(tool.UsageError) as excinfo:
        tool._load_resume_rejections(
            path, tenant_id=tenant_id, profile_id=profile_id
        )
    assert "inconsistent" in str(excinfo.value)


def test_a_checkpoint_with_a_non_string_row_id_is_refused(tmp_path):
    """A row id that is not a string is not a row id.

    The inventory is the set of rows the resumed run excludes.  An
    entry that is not a string cannot be turned into a row id at all,
    and the tool must refuse the checkpoint rather than skip the entry
    and continue with a partial inventory.
    """
    tenant_id = uuid4()
    profile_id = "ollama:some-model:768:none:8000"
    path = tmp_path / "non-string-id.json"
    _complete_checkpoint(path, tenant_id, profile_id, row_ids=[uuid4()])

    document = json.loads(path.read_text(encoding="utf-8"))
    document["rejected_row_ids"] = [12345]
    document["resume"]["rejected_row_ids_recorded"] = 1
    document["resume"]["rejected_row_ids_total"] = 1
    _write_checkpoint(path, document)

    with pytest.raises(tool.UsageError) as excinfo:
        tool._load_resume_rejections(
            path, tenant_id=tenant_id, profile_id=profile_id
        )
    message = str(excinfo.value)
    assert "not a string" in message
    assert "cannot be established" in message
    assert "--full-retry" in message


def test_a_checkpoint_with_a_malformed_row_id_is_refused(tmp_path):
    """A row id that is not a UUID is refused, not skipped."""
    tenant_id = uuid4()
    profile_id = "ollama:some-model:768:none:8000"
    path = tmp_path / "malformed-id.json"
    _complete_checkpoint(path, tenant_id, profile_id, row_ids=[uuid4()])

    document = json.loads(path.read_text(encoding="utf-8"))
    document["rejected_row_ids"] = ["not-a-uuid"]
    document["resume"]["rejected_row_ids_recorded"] = 1
    document["resume"]["rejected_row_ids_total"] = 1
    _write_checkpoint(path, document)

    with pytest.raises(tool.UsageError) as excinfo:
        tool._load_resume_rejections(
            path, tenant_id=tenant_id, profile_id=profile_id
        )
    message = str(excinfo.value)
    assert "invalid row id" in message
    assert "cannot be established" in message
    assert "--full-retry" in message


def test_a_checkpoint_with_a_duplicated_row_id_is_refused(tmp_path):
    """A duplicate in place of a missing row is refused.

    The length counters cannot see this: the inventory has exactly as
    many entries as it claims.  It has one row twice and therefore one
    rejected row fewer than the checkpoint says it has.
    """
    tenant_id = uuid4()
    profile_id = "ollama:some-model:768:none:8000"
    path = tmp_path / "duplicate-id.json"
    row_id = uuid4()
    _complete_checkpoint(path, tenant_id, profile_id, row_ids=[row_id])

    document = json.loads(path.read_text(encoding="utf-8"))
    document["rejected_row_ids"] = [str(row_id), str(row_id)]
    document["resume"]["rejected_row_ids_recorded"] = 2
    document["resume"]["rejected_row_ids_total"] = 2
    _write_checkpoint(path, document)

    with pytest.raises(tool.UsageError) as excinfo:
        tool._load_resume_rejections(
            path, tenant_id=tenant_id, profile_id=profile_id
        )
    message = str(excinfo.value)
    assert "duplicate row id" in message
    assert "cannot be established" in message
    assert "--full-retry" in message


def test_a_checkpoint_with_an_equivalent_but_differently_spelled_row_id_is_refused(
    tmp_path,
):
    """Two spellings of one UUID are one row, not two.

    ``UUID`` accepts the upper case form, the braced form and the
    ``urn:uuid:`` form.  They are the same row, so a checkpoint that
    lists two of them holds a duplicate -- and the length counters would
    not notice.
    """
    tenant_id = uuid4()
    profile_id = "ollama:some-model:768:none:8000"
    path = tmp_path / "equivalent-ids.json"
    row_id = uuid4()
    _complete_checkpoint(path, tenant_id, profile_id, row_ids=[row_id])

    canonical = str(row_id)
    upper = canonical.upper()
    braced = "{" + canonical + "}"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["rejected_row_ids"] = [upper, braced]
    document["resume"]["rejected_row_ids_recorded"] = 2
    document["resume"]["rejected_row_ids_total"] = 2
    _write_checkpoint(path, document)

    with pytest.raises(tool.UsageError) as excinfo:
        tool._load_resume_rejections(
            path, tenant_id=tenant_id, profile_id=profile_id
        )
    message = str(excinfo.value)
    assert "duplicate row id" in message
    assert canonical in message
    assert "--full-retry" in message


def test_a_checkpoint_with_distinct_row_ids_is_still_accepted(tmp_path):
    """The strict check does not refuse a checkpoint that is genuinely fine.

    The refusal of the duplicate must not be a blanket refusal: a
    checkpoint whose inventory holds distinct, valid UUIDs is the normal
    case and has to resume.
    """
    tenant_id = uuid4()
    profile_id = "ollama:some-model:768:none:8000"
    path = tmp_path / "distinct-ids.json"
    row_ids = [uuid4() for _ in range(3)]
    _complete_checkpoint(path, tenant_id, profile_id, row_ids=row_ids)

    excluded = tool._load_resume_rejections(
        path, tenant_id=tenant_id, profile_id=profile_id
    )
    assert len(excluded) == 3
    assert {str(row_id) for row_id, _reason in excluded} == {
        str(row_id) for row_id in row_ids
    }


def test_a_checkpoint_with_a_damaged_row_id_is_refused_before_the_database_is_touched(
    tmp_path, monkeypatch
):
    """The refusal happens before a session is opened, not after it.

    The same is true for a damaged *ID* as for a damaged counter: the
    session factory is replaced by one that fails the test when it is
    called.
    """
    tenant_id = uuid4()
    profile_id = "ollama:some-model:768:none:8000"
    path = tmp_path / "damaged-id.json"
    _complete_checkpoint(path, tenant_id, profile_id, row_ids=[uuid4()])

    document = json.loads(path.read_text(encoding="utf-8"))
    document["rejected_row_ids"] = ["not-a-uuid"]
    document["resume"]["rejected_row_ids_recorded"] = 1
    document["resume"]["rejected_row_ids_total"] = 1
    _write_checkpoint(path, document)

    def _explode(*args, **kwargs):
        raise AssertionError("the database must not be touched")

    monkeypatch.setattr(tool, "_default_session_factory", _explode)

    exit_code = tool.main(
        [
            "--tenant",
            str(tenant_id),
            "--apply",
            "--confirm-tenant",
            str(tenant_id),
            "--resume-from",
            str(path),
            "--report",
            str(tmp_path / "report.json"),
        ]
    )
    assert exit_code == tool.EXIT_USAGE
    assert not (tmp_path / "report.json").exists()


def test_a_checkpoint_with_the_legacy_truncation_flag_is_refused(tmp_path):
    """Two statements that disagree mean the checkpoint cannot be trusted."""
    tenant_id = uuid4()
    profile_id = "ollama:some-model:768:none:8000"
    path = tmp_path / "legacy-flag.json"
    _complete_checkpoint(path, tenant_id, profile_id, row_ids=[uuid4()])

    document = json.loads(path.read_text(encoding="utf-8"))
    document["rejected_row_ids_truncated"] = True
    _write_checkpoint(path, document)

    with pytest.raises(tool.UsageError) as excinfo:
        tool._load_resume_rejections(
            path, tenant_id=tenant_id, profile_id=profile_id
        )
    assert "truncated" in str(excinfo.value)


def test_an_unsafe_checkpoint_is_refused_before_the_database_is_touched(
    session, tenant, tmp_path, monkeypatch
):
    """The refusal happens before a session is opened, not after it.

    The session factory is replaced by one that fails the test when it
    is called: a refusal that had opened a connection would raise
    instead of returning the usage code.
    """
    tenant_id, _alert_id = tenant
    profile = _active_profile()
    path = tmp_path / "truncated.json"
    _complete_checkpoint(path, tenant_id, profile.profile_id, row_ids=[uuid4()])
    document = json.loads(path.read_text(encoding="utf-8"))
    document["resume"]["rejected_row_ids_complete"] = False
    _write_checkpoint(path, document)

    def _explode(*args, **kwargs):
        raise AssertionError("the database must not be touched")

    monkeypatch.setattr(tool, "_default_session_factory", _explode)

    exit_code = tool.main(
        [
            "--tenant",
            str(tenant_id),
            "--apply",
            "--confirm-tenant",
            str(tenant_id),
            "--resume-from",
            str(path),
            "--report",
            str(tmp_path / "report.json"),
        ]
    )
    assert exit_code == tool.EXIT_USAGE
    assert not (tmp_path / "report.json").exists()


def test_the_full_retry_does_not_read_a_checkpoint_at_all(
    session, tenant, tmp_path, monkeypatch
):
    """``--full-retry`` starts with no exclusion -- it is not a resume.

    It never reads the checkpoint, so it does not depend on the
    completeness of an exclusion inventory: that is the recovery path
    of a checkpoint that cannot be resumed.
    """
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 1, malformed=1)
    report_path = tmp_path / "first.json"

    first = tool.execute(
        _apply_options(tenant_id, profile, tmp_path, report_path=report_path),
        session_factory=_recording_factory(),
    )
    assert first.report["totals"]["rows_rejected"] == 1

    # The checkpoint is unusable -- and the full retry does not care.
    document = json.loads(report_path.read_text(encoding="utf-8"))
    document["resume"]["rejected_row_ids_complete"] = False
    _write_checkpoint(report_path, document)

    def _explode(*args, **kwargs):
        raise AssertionError("the full retry must not read a checkpoint")

    monkeypatch.setattr(tool, "_load_resume_rejections", _explode)

    retry = tool.execute(
        _apply_options(tenant_id, profile, tmp_path, full_retry=True),
        session_factory=_recording_factory(),
    )
    # The rejected row is examined again.
    assert retry.report["totals"]["rows_examined"] == 1
    assert retry.report["totals"]["rows_rejected"] == 1
    assert retry.report["scope"]["full_retry"] is True
    assert retry.report["scope"]["resume_from"] is None


def test_more_than_a_thousand_rejected_rows_keep_a_complete_id_inventory(
    session, tenant, tmp_path
):
    """The human-readable details are capped; the ID inventory is not.

    The fixture crosses the default cap of 1 000 entries on purpose: a
    test with a handful of mocked rows would not prove anything about
    the boundary.  The details are truncated -- the *inventory* is
    complete, and it is the inventory a resume needs.
    """
    tenant_id, _alert_id = tenant
    profile = _profile()
    count = tool.DEFAULT_MAX_REPORT_ENTRIES + 5
    _seed_many_malformed(session, tenant_id, profile, count)
    report_path = tmp_path / "many.json"

    result = tool.execute(
        _apply_options(tenant_id, profile, tmp_path, report_path=report_path),
        session_factory=_recording_factory(),
    )

    assert result.report["totals"]["rows_rejected"] == count
    # The details are capped ...
    assert len(result.report["rejections"]) == tool.DEFAULT_MAX_REPORT_ENTRIES
    assert result.report["rejections_truncated"] is True
    assert result.report["resume"]["rejections_detail_truncated"] is True
    # ... and the inventory is not.
    assert len(result.report["rejected_row_ids"]) == count
    assert result.report["resume"]["rejected_row_ids_complete"] is True
    assert result.report["resume"]["rejected_row_ids_recorded"] == count
    assert result.report["resume"]["rejected_row_ids_total"] == count

    # The checkpoint is therefore usable, and it excludes every row.
    prior = tool._load_resume_rejections(
        report_path, tenant_id=tenant_id, profile_id=profile.profile_id
    )
    assert len(prior) == count

    resumed = tool.execute(
        _apply_options(tenant_id, profile, tmp_path, prior_rejections=prior),
        session_factory=_recording_factory(),
    )
    assert resumed.report["totals"]["rows_examined"] == 0
    assert (
        resumed.report["estimate"]["initial_typed_null_rows_excluding_prior_rejections"]
        == 0
    )


# ---------------------------------------------------------------------------
# 11. The report of a mutating run is not optional
# ---------------------------------------------------------------------------


def test_apply_without_a_report_is_refused_before_the_database_is_touched(
    session, tenant, monkeypatch, capsys
):
    """``--apply`` without ``--report`` is a usage error.

    The session factory is replaced by one that fails the test when it
    is called, so the refusal is proved to happen before a connection
    is opened -- and before anything is written.
    """
    tenant_id, _alert_id = tenant

    def _explode(*args, **kwargs):
        raise AssertionError("the database must not be touched")

    monkeypatch.setattr(tool, "_default_session_factory", _explode)

    with pytest.raises(SystemExit) as excinfo:
        tool.main(
            [
                "--tenant",
                str(tenant_id),
                "--apply",
                "--confirm-tenant",
                str(tenant_id),
            ]
        )
    assert excinfo.value.code == tool.EXIT_USAGE
    captured = capsys.readouterr()
    assert "--report" in captured.err


def test_the_module_refuses_an_apply_run_without_a_report_path(session, tenant):
    """The safeguard cannot be bypassed through the module either."""
    tenant_id, _alert_id = tenant
    profile = _profile()

    def _explode(*args, **kwargs):
        raise AssertionError("the database must not be touched")

    with pytest.raises(tool.UsageError):
        tool.execute(
            _options(tenant_id, profile, apply=True),
            session_factory=_explode,
        )


def test_apply_with_a_report_persists_its_per_batch_checkpoint(
    session, tenant, tmp_path, monkeypatch
):
    """The report is written after every batch, not only at the end."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 4)
    report_path = tmp_path / "report.json"

    written: list[dict] = []
    original = tool.write_report_atomic

    def _record(path, document):
        written.append(document)
        return original(path, document)

    monkeypatch.setattr(tool, "write_report_atomic", _record)

    result = tool.execute(
        _apply_options(tenant_id, profile, tmp_path, batch_size=2),
        session_factory=_recording_factory(),
    )

    assert result.exit_code == 0
    # Two batches, so at least two in-progress checkpoints and the final
    # one.
    checkpoints = [document for document in written if document["run"]["final"] is False]
    assert len(checkpoints) == 2
    assert [document["outcome"] for document in checkpoints] == ["in_progress", "in_progress"]
    assert checkpoints[0]["totals"]["rows_converted"] == 2
    assert checkpoints[1]["totals"]["rows_converted"] == 4
    # The final document is on disk.
    final = json.loads(report_path.read_text(encoding="utf-8"))
    assert final["run"]["final"] is True
    assert final["totals"]["rows_converted"] == 4


def test_a_dry_run_without_a_report_is_supported(session, tenant):
    """A dry run writes nothing, so it needs no report path."""
    tenant_id, alert_id = tenant
    profile = _profile()
    _seed(session, tenant_id, alert_id, profile, 2)

    result = tool.execute(
        _options(tenant_id, profile),
        session_factory=_recording_factory(),
    )
    assert result.exit_code == tool.EXIT_OK
    assert result.outcome == "dry_run"
    assert result.report["run"]["mode"] == "dry_run"
    assert _typed_null_rows(session, tenant_id, profile.profile_id) == 2
