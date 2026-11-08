"""End-to-end ingest pipeline test: real API -> real PostgreSQL -> real
Redis broker -> real Celery workers (ingest, processing, enrichment queues).

Gate: RUN_E2E=1 plus TEST_DATABASE_URL / TEST_DATABASE_URL_ASYNC pointing at
the disposable database the external workers also use. CI never sets these;
the test skips there.

External services intentionally NOT available in this environment:
- OpenSearch: disabled -> the index task completes as an explicit skip
  (skipped_unavailable), no failure DLQ entry, no fabricated success.
- Ollama: the embedding task reports ``skipped_embedding_unavailable``.
- Copilot summary: task reports explicit ``skipped``.
No Hugging Face or Ollama downloads happen anywhere in this test.
"""

import os
import sys
import time
from uuid import uuid4

import pytest

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

RUN_E2E = os.environ.get("RUN_E2E") == "1" and os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not RUN_E2E,
    reason="requires RUN_E2E=1 with TEST_DATABASE_URL/TEST_REDIS_BROKER and externally started workers",
)

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)

CORRELATION = os.environ.get("E2E_CORRELATION", f"it-e2e-{uuid4().hex[:12]}")


def asyncio_run(coro):
    import asyncio

    return asyncio.run(coro)


async def _post_event(payload):
    from httpx import ASGITransport, AsyncClient

    from app.core.dependencies import get_current_user
    from app.main import app

    class OverrideUser:
        tenant_id = payload["_tenant_id"]
        id = payload["_user_id"]
        is_active = True
        role = "admin"

    async def override_user():
        return OverrideUser()

    app.dependency_overrides[get_current_user] = override_user
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Transient broker hiccups surface as 503 (the documented
            # dual-write behavior); retry briefly, test-side only.
            resp = None
            for _attempt in range(3):
                resp = await client.post(
                    "/api/v1/ingest/event",
                    json={k: v for k, v in payload.items() if not k.startswith("_")},
                    headers={"X-Correlation-ID": payload["correlation_id"]},
                )
                if resp.status_code != 503:
                    break
                time.sleep(3)
        return resp
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def _wait_for(predicate, timeout=180, interval=2.0, desc=""):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timeout waiting for {desc}; last={last}")


def _refetch_jobs(url, alert_id):
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from app.db.models.enrichment import EnrichmentJob

    engine = create_engine(url)
    try:
        with sessionmaker(bind=engine)() as s:
            return s.execute(
                select(EnrichmentJob).where(EnrichmentJob.alert_id == alert_id)
            ).scalars().all()
    finally:
        engine.dispose()


def _sync_status(url, correlation):
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from app.db.models.raw_event import RawEvent

    engine = create_engine(url)
    try:
        with sessionmaker(bind=engine)() as s:
            row = s.execute(
                select(RawEvent.status).where(RawEvent.correlation_id == correlation)
            ).scalars().all()
            return row[0] if row else None
    finally:
        engine.dispose()


def _count_dlq(url, correlation, stage):
    from sqlalchemy import create_engine, func, select
    from sqlalchemy.orm import sessionmaker

    from app.db.models.ingest_dlq import IngestDLQ

    engine = create_engine(url)
    try:
        with sessionmaker(bind=engine)() as s:
            return s.execute(
                select(func.count())
                .select_from(IngestDLQ)
                .where(IngestDLQ.correlation_id == correlation, IngestDLQ.stage == stage)
            ).scalar_one()
    finally:
        engine.dispose()


def test_full_pipeline_end_to_end(monkeypatch):
    from sqlalchemy import func, select

    from app.db.models.alert_embedding import AlertEmbedding
    from app.db.models.alert_ioc import AlertIOC
    from app.db.models.enrichment import EnrichmentJob
    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.raw_event import RawEvent
    from app.db.models.tenant import Tenant
    from app.db.models.user import User

    url = os.environ["TEST_DATABASE_URL"]
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(url)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as s:
        t, u = uuid4(), uuid4()
        s.add(Tenant(id=t, name=f"e2e-{t.hex[:10]}"))
        s.flush()
        s.add(User(id=u, tenant_id=t, email=f"e2e{u.hex[:8]}@example.test", hashed_password="x" * 20, role="admin"))
        s.commit()

    payload = {
        "_tenant_id": t,
        "_user_id": u,
        "source": "firewall",
        "event_type": "login_attempt",
        "payload": {"ip": "203.0.113.77", "user": "admin", "status": "failed"},
        "correlation_id": CORRELATION,
    }

    resp = asyncio_run(_post_event(payload))
    assert resp.status_code == 202, (resp.status_code, resp.text)
    body = resp.json()
    assert body["status"] == "queued"
    task_id = body["task_id"]

    # The ingest task must reach terminal SUCCESS in the real result
    # backend — not inferred from worker ping or the queued response.
    from app.workers.celery_app import celery_app

    result = celery_app.AsyncResult(task_id)
    _wait_for(lambda: result.ready(), timeout=180, desc="ingest task terminal state")
    assert result.state == "SUCCESS", (result.state, result.result)

    # Core lifecycle: raw event completed.
    _wait_for(
        lambda: _sync_status(url, CORRELATION) == "completed",
        desc="raw event completed",
    )

    with Session() as s:
        raw = s.execute(
            select(RawEvent).where(RawEvent.correlation_id == CORRELATION)
        ).scalar_one()

        # Exactly one normalized alert for this correlation's raw event.
        alerts = s.execute(
            select(NormalizedAlert).where(NormalizedAlert.raw_event_id == raw.id)
        ).scalars().all()
        assert len(alerts) == 1, len(alerts)
        alert = alerts[0]
        assert alert.tenant_id == t

        # IOC rows exist once and are tenant-scoped.
        iocs = s.execute(
            select(AlertIOC).where(
                AlertIOC.alert_id == alert.id, AlertIOC.tenant_id == t
            )
        ).scalars().all()
        assert len(iocs) >= 1
        assert len({(i.ioc_type, i.ioc_value) for i in iocs}) == len(iocs)

        # Downstream: enrichment job dispatched (processing queue ran
        # dispatch_enrichment_jobs) and reached a terminal state (the
        # enrichment-queue consumer ran run_enrichment_job).
        jobs = _wait_for(
            lambda: _refetch_jobs(url, alert.id),
            desc="enrichment jobs",
        )
        _wait_for(
            lambda: all(
                j.status in ("success", "skipped", "failed")
                for j in _refetch_jobs(url, alert.id)
            ),
            desc="enrichment jobs terminal",
        )
        assert all(j.celery_task_id for j in jobs)

        enrichment_identity_before_replay = sorted(
            (j.provider, j.ioc_type, j.ioc_value)
            for j in s.execute(
                select(EnrichmentJob).where(EnrichmentJob.tenant_id == t)
            ).scalars().all()
        )
        assert enrichment_identity_before_replay

        # Indexing: OpenSearch is disabled in this environment, so the
        # index task (enrichment queue) completes as an explicit skip —
        # no failure DLQ entry, and the pipeline is unaffected. The
        # enrichment-queue consumer's liveness is proven by the
        # run_enrichment_job terminal states above (same queue the index
        # task routes to).
        index_dlq = _count_dlq(url, CORRELATION, "indexing")
        assert index_dlq == 0

        # No embedding rows: Ollama unavailable -> explicit skip, alert
        # still usable.
        emb_count = s.execute(
            select(func.count())
            .select_from(AlertEmbedding)
            .where(AlertEmbedding.alert_id == alert.id)
        ).scalar_one()
        assert emb_count == 0

        # Keep references for the replay assertions.
        ioc_signature = {(i.ioc_type, i.ioc_value) for i in iocs}

    # ---- Replay the same event: idempotent, no duplicate alert/IOC ----
    resp2 = asyncio_run(_post_event(payload))
    assert resp2.status_code == 202, (resp2.status_code, resp2.text)
    task_id2 = resp2.json()["task_id"]
    result2 = celery_app.AsyncResult(task_id2)
    _wait_for(lambda: result2.ready(), timeout=180, desc="replay task terminal")
    assert result2.state == "SUCCESS", (result2.state, result2.result)

    with Session() as s:
        raws = s.execute(
            select(RawEvent).where(RawEvent.correlation_id == CORRELATION)
        ).scalars().all()
        assert len(raws) == 2
        alert_count = s.execute(
            select(func.count())
            .select_from(NormalizedAlert)
            .where(NormalizedAlert.tenant_id == t)
        ).scalar_one()
        assert alert_count == 1  # dedup folded the replay
        ioc_count = s.execute(
            select(func.count())
            .select_from(AlertIOC)
            .where(AlertIOC.tenant_id == t)
        ).scalar_one()
        assert ioc_count == len(ioc_signature)  # unchanged

        # Idempotent enrichment under replay: exactly the same logical
        # enrichment jobs exist after the replayed event completes.
        replay_jobs = s.execute(
            select(EnrichmentJob).where(EnrichmentJob.tenant_id == t)
        ).scalars().all()
        assert sorted(
            (j.provider, j.ioc_type, j.ioc_value) for j in replay_jobs
        ) == enrichment_identity_before_replay
    engine.dispose()
