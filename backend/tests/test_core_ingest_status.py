"""Core-ingest status semantics and ML-cold-start integration tests.

Requires a disposable PostgreSQL with migrations applied
(TEST_DATABASE_URL / TEST_DATABASE_URL_ASYNC). CI skips these; they are run
against a real database in this workspace. Credentials are test-only.

State model under test:
- raw_events.status: received -> persisted -> queued -> processing ->
  completed (core ingest terminal state) | failed (CORE ingest failure only).
- A downstream (post-ingest dispatch / realtime publish) failure after the
  core commit is recorded in ingest_dlq with its own stage and must NEVER
  regress raw_events.status from completed to failed.
"""

import os
import sys
from uuid import uuid4

import pytest

os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"),
    reason="requires TEST_DATABASE_URL (disposable PostgreSQL with migrations applied)",
)

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)


@pytest.fixture(scope="module")
def sync_session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as session:
        yield session
    engine.dispose()


@pytest.fixture()
def tenant_with_user(sync_session):
    from app.db.models.tenant import Tenant
    from app.db.models.user import User

    t, u = uuid4(), uuid4()
    sync_session.add(Tenant(id=t, name=f"it-{t.hex[:10]}"))
    sync_session.flush()
    sync_session.add(
        User(id=u, tenant_id=t, email=f"it{u.hex[:8]}@example.test", hashed_password="x" * 20, role="admin")
    )
    sync_session.commit()
    return t


def _persist_raw_event(sync_session, tenant_id):
    from app.db.models.raw_event import RawEvent

    raw_id, corr = uuid4(), f"it-{uuid4().hex[:12]}"
    sync_session.add(
        RawEvent(
            id=raw_id,
            tenant_id=tenant_id,
            correlation_id=corr,
            source_label="firewall",
            payload={
                "event": {
                    "source": "firewall",
                    "event_type": "login_attempt",
                    "payload": {"ip": "203.0.113.10", "user": "svc-backup", "status": "failed"},
                }
            },
            status="queued",
        )
    )
    sync_session.commit()
    return raw_id, corr


def _run_core(event):
    """Execute the real core ingest orchestration (no celery machinery).

    Callers are responsible for patching publish_new_alert (realtime fanout)
    unless the test specifically exercises it."""
    from app.workers.tasks.ingest import run_process_ingest_event

    return run_process_ingest_event(event)


def _event_for(raw_id, tenant_id, correlation_id):
    return {
        "tenant_id": str(tenant_id),
        "raw_event_id": str(raw_id),
        "correlation_id": correlation_id,
        "event": {
            "source": "firewall",
            "event_type": "login_attempt",
            "payload": {"ip": "203.0.113.10", "user": "svc-backup", "status": "failed"},
        },
    }


def _stub_dispatch(monkeypatch, calls):
    """Replace the real broker publish with an in-process recorder (fast,
    deterministic happy path for tests that don't inject failures)."""

    def _fake_dispatch(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(
        "app.pipelines.post_ingest.dispatch_post_ingest_pipeline", _fake_dispatch
    )


def _raw_status(sync_session, raw_id):
    from sqlalchemy import select

    from app.db.models.raw_event import RawEvent

    return sync_session.execute(
        select(RawEvent.status).where(RawEvent.id == raw_id)
    ).scalar_one()


def test_downstream_dispatch_failure_keeps_core_completed(
    sync_session, tenant_with_user, monkeypatch
):
    """Failure injection: the post-ingest dispatch raises AFTER the core
    commit. The raw event must stay completed and a durable downstream
    failure record must exist."""
    from sqlalchemy import select

    from app.db.models.ingest_dlq import IngestDLQ
    import app.workers.tasks.ingest as ingest_task_module

    t = tenant_with_user
    raw_id, corr = _persist_raw_event(sync_session, t)

    def _boom(**kwargs):
        raise ImportError(
            "cannot import name 'extract_iocs_task' from 'app.workers.tasks.phase2' (simulated original defect)"
        )

    monkeypatch.setattr(ingest_task_module, "publish_new_alert", lambda **kwargs: None)
    monkeypatch.setattr(
        "app.pipelines.post_ingest.dispatch_post_ingest_pipeline",
        _boom,
    )

    result = _run_core(_event_for(raw_id, t, corr))

    assert result["alert_id"], result
    assert result["post_ingest"]["post_ingest_dispatch"] == "failed"
    # CORE status untouched: completed, not failed.
    assert _raw_status(sync_session, raw_id) == "completed"
    # Durable downstream failure with full correlation context.
    dlq = sync_session.execute(
        select(IngestDLQ).where(
            IngestDLQ.correlation_id == corr, IngestDLQ.stage == "post_ingest_dispatch"
        )
    ).scalars().all()
    assert len(dlq) == 1
    assert str(dlq[0].tenant_id) == str(t)
    assert str(dlq[0].raw_event_id) == str(raw_id)
    assert str(dlq[0].alert_id) == result["alert_id"]
    assert "extract_iocs_task" in dlq[0].error_message


def test_realtime_publish_failure_keeps_core_completed(
    sync_session, tenant_with_user, monkeypatch
):
    from sqlalchemy import select

    from app.db.models.ingest_dlq import IngestDLQ
    import app.workers.tasks.ingest as ingest_task_module

    t = tenant_with_user
    raw_id, corr = _persist_raw_event(sync_session, t)
    dispatch_calls: list = []
    _stub_dispatch(monkeypatch, dispatch_calls)

    def _boom(**kwargs):
        raise ConnectionError("redis publisher down (injected)")

    monkeypatch.setattr(ingest_task_module, "publish_new_alert", _boom)
    result = _run_core(_event_for(raw_id, t, corr))
    assert result["alert_id"]
    assert _raw_status(sync_session, raw_id) == "completed"
    assert "failed=1" in result["post_ingest"]["realtime_publish"]
    dlq = sync_session.execute(
        select(IngestDLQ).where(
            IngestDLQ.correlation_id == corr, IngestDLQ.stage == "realtime_publish"
        )
    ).scalars().all()
    assert len(dlq) >= 1


def test_replay_is_idempotent_alerts_and_iocs(sync_session, tenant_with_user, monkeypatch):
    """Replaying the same correlation/event must not duplicate alerts or IOC
    rows (dedup upserts duplicate_count instead)."""
    from sqlalchemy import func, select

    from app.db.models.alert_ioc import AlertIOC
    from app.db.models.normalized_alert import NormalizedAlert
    import app.workers.tasks.ingest as ingest_task_module

    t = tenant_with_user
    raw_id, corr = _persist_raw_event(sync_session, t)
    event = _event_for(raw_id, t, corr)
    monkeypatch.setattr(ingest_task_module, "publish_new_alert", lambda **kw: None)
    dispatch_calls: list = []
    _stub_dispatch(monkeypatch, dispatch_calls)

    first = _run_core(event)
    second = _run_core(event)

    assert first["alert_id"] and second["alert_id"]
    assert first["post_ingest"]["post_ingest_dispatch"] == "dispatched"
    assert len(dispatch_calls) == 2  # dispatched on both replays; dedup folds persistence
    # Exactly one alert for the tenant (dedup folds the replay).
    per_tenant = sync_session.execute(
        select(func.count())
        .select_from(NormalizedAlert)
        .where(NormalizedAlert.tenant_id == t)
    ).scalar_one()
    assert per_tenant == 1, per_tenant
    ioc_rows = sync_session.execute(
        select(AlertIOC.ioc_type, AlertIOC.ioc_value).where(AlertIOC.tenant_id == t)
    ).all()
    assert len(ioc_rows) == len(set(ioc_rows))  # no duplicates
    assert _raw_status(sync_session, raw_id) == "completed"


def test_core_ingest_does_not_invoke_model_loader(sync_session, tenant_with_user, monkeypatch):
    """The core ingest path must never load/download an embedding model —
    even if someone reintroduces a call, this test fails loudly."""
    import app.services.embedding as embedding_module

    def _no_model(*args, **kwargs):
        raise AssertionError(
            "core ingest attempted to load the embedding model (SentenceTransformer)"
        )

    monkeypatch.setattr(embedding_module, "_get_model", _no_model)
    monkeypatch.setattr(embedding_module, "get_embedding", _no_model)

    import app.db.repositories.ingest as repo_module

    monkeypatch.setattr(repo_module, "get_embedding", _no_model, raising=False)

    import app.workers.tasks.ingest as ingest_task_module

    monkeypatch.setattr(ingest_task_module, "publish_new_alert", lambda **kw: None)

    t = tenant_with_user
    raw_id, corr = _persist_raw_event(sync_session, t)
    result = _run_core(_event_for(raw_id, t, corr))
    assert result["alert_id"]
    assert _raw_status(sync_session, raw_id) == "completed"


def test_persisted_alert_has_usable_state_without_embedding(sync_session, tenant_with_user, monkeypatch):
    """A successful core ingest leaves a fully usable alert even though no
    embedding was generated in the core path (embedding is downstream and
    optional)."""
    from sqlalchemy import select

    from app.db.models.normalized_alert import NormalizedAlert
    import app.workers.tasks.ingest as ingest_task_module

    monkeypatch.setattr(ingest_task_module, "publish_new_alert", lambda **kw: None)

    t = tenant_with_user
    raw_id, corr = _persist_raw_event(sync_session, t)
    dispatch_calls: list = []
    _stub_dispatch(monkeypatch, dispatch_calls)
    result = _run_core(_event_for(raw_id, t, corr))
    assert result["post_ingest"]["post_ingest_dispatch"] == "dispatched"

    from uuid import UUID as _UUID

    alert = sync_session.get(NormalizedAlert, _UUID(result["alert_id"]))
    assert alert is not None
    assert alert.title
    assert alert.severity in {"low", "medium", "high", "critical"}
    assert alert.lifecycle_state == "new"
    assert alert.raw_event_id == raw_id
