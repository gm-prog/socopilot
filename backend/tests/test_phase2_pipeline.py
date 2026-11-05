"""Phase 2 pipeline contract tests: imports, registration, routing, signatures.

These are static/unit-level: they prove the post-ingest pipeline imports,
that every referenced Celery task exists exactly once with a stable name,
and that the effective queue routes match the Compose worker subscriptions
(worker-ingest -Q ingest, worker-processing -Q processing,
worker-enrichment -Q enrichment). Real-broker execution is covered by the
gated integration tests (RUN_E2E=1).
"""

import os

os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

import pytest  # noqa: E402

from app.pipelines.post_ingest import (  # noqa: E402
    build_post_ingest_signatures,
    dispatch_post_ingest_pipeline,
)
from app.workers.celery_app import celery_app  # noqa: E402
from app.workers.tasks import enrichment, health, ingest, ingest_pipeline, phase2  # noqa: E402,F401

CORE_TASK_NAMES = [
    "app.workers.tasks.ingest.process_ingest_event",
    "app.workers.tasks.enrichment.run_enrichment_job",
    "app.workers.tasks.phase2.dispatch_enrichment_jobs",
    "app.workers.tasks.phase2.generate_copilot_summary_task",
    "app.workers.tasks.phase2.index_alert_opensearch",
    "app.workers.tasks.phase2.generate_alert_embedding",
]


def test_post_ingest_imports_and_all_tasks_registered():
    # The original defect: post_ingest imported phase2 symbols that did not
    # exist, so importing the pipeline raised ImportError in the worker.
    registry = celery_app.tasks
    for name in CORE_TASK_NAMES:
        assert name in registry, f"task not registered: {name}"


def test_no_duplicate_task_registrations():
    # A previous version of phase2.py registered index_alert_opensearch
    # twice under the same name. Assert each canonical name maps to exactly
    # one task object and the module defines each task function once.
    registry = celery_app.tasks
    for name in CORE_TASK_NAMES:
        assert registry[name].name == name
    import inspect

    for module in (phase2,):
        for name in CORE_TASK_NAMES:
            if not name.startswith("app.workers.tasks.phase2."):
                continue
            func_name = name.rsplit(".", 1)[-1]
            obj = getattr(module, func_name)
            assert obj.name == name
            # exactly one def in the module source
            source = inspect.getsource(module)
            assert source.count(f'def {func_name}(') == 1, func_name


@pytest.mark.parametrize(
    ("task_name", "expected_queue"),
    [
        ("app.workers.tasks.ingest.process_ingest_event", "ingest"),
        ("app.workers.tasks.phase2.dispatch_enrichment_jobs", "processing"),
        ("app.workers.tasks.phase2.generate_copilot_summary_task", "processing"),
        ("app.workers.tasks.phase2.generate_alert_embedding", "processing"),
        ("app.workers.tasks.phase2.index_alert_opensearch", "enrichment"),
        ("app.workers.tasks.enrichment.run_enrichment_job", "enrichment"),
    ],
)
def test_effective_queue_routes_match_worker_subscriptions(task_name, expected_queue):
    """Effective routes (task_routes) must send every task to a queue with a
    live Compose consumer. apply_async must NOT override the queue: an
    explicit queue= argument would take precedence over task_routes and
    previously sent the indexing task to worker-processing instead of
    worker-enrichment."""
    route = celery_app.amqp.router.route({}, task_name)
    assert route["queue"].name == expected_queue, task_name


def test_dispatch_does_not_override_queues(monkeypatch):
    """The pipeline must publish without a queue= override so task_routes
    decide the destination."""
    captured = []

    class FakeSig:
        def __init__(self, name):
            self.name = name

        def apply_async(self, **kwargs):
            captured.append((self.name, kwargs))
            return None

    import app.pipelines.post_ingest as pi

    chain_sig = FakeSig("chain")
    group_sig = FakeSig("group")
    monkeypatch.setattr(pi, "chain", lambda *a, **k: chain_sig)
    monkeypatch.setattr(pi, "group", lambda *a, **k: group_sig)

    dispatch_post_ingest_pipeline(
        alert_id="00000000-0000-0000-0000-000000000001",
        tenant_id="00000000-0000-0000-0000-000000000002",
        correlation_id="corr-route-test",
        raw_event_id=None,
    )
    for _name, kwargs in captured:
        assert "queue" not in kwargs, kwargs


def test_post_ingest_signature_composition():
    """Chain = enrichment dispatch -> copilot summary; group = indexing +
    embedding. IOC extraction is NOT a post-ingest stage: the core pipeline
    already extracts and persists IOCs in the alert transaction."""
    main_chain, parallel = build_post_ingest_signatures(
        alert_id="00000000-0000-0000-0000-000000000001",
        tenant_id="00000000-0000-0000-0000-000000000002",
        correlation_id="corr-compose",
        raw_event_id="00000000-0000-0000-0000-000000000003",
    )
    chain_names = [t.task for t in main_chain.tasks]
    group_names = [t.task for t in parallel.tasks]
    assert chain_names == [
        "app.workers.tasks.phase2.dispatch_enrichment_jobs",
        "app.workers.tasks.phase2.generate_copilot_summary_task",
    ]
    assert sorted(group_names) == [
        "app.workers.tasks.phase2.generate_alert_embedding",
        "app.workers.tasks.phase2.index_alert_opensearch",
    ]
    header = main_chain.tasks[0].args[0]
    assert header == {
        "alert_id": "00000000-0000-0000-0000-000000000001",
        "tenant_id": "00000000-0000-0000-0000-000000000002",
        "correlation_id": "corr-compose",
        "raw_event_id": "00000000-0000-0000-0000-000000000003",
    }


def test_copilot_summary_task_skips_without_fabricating():
    header = {
        "alert_id": "00000000-0000-0000-0000-000000000001",
        "tenant_id": "00000000-0000-0000-0000-000000000002",
        "correlation_id": "corr-copilot",
    }
    result = phase2.generate_copilot_summary_task.run(header)
    assert result["copilot_summary"] == "skipped"
    assert result["copilot_summary_reason"] == "copilot_summary_service_not_configured"
    assert "summary" not in result  # no fabricated content


def test_index_task_handles_missing_alert_without_raising():
    """Indexing is optional downstream work: a missing alert (e.g. purged
    between dispatch and execution) records a skip, not a pipeline error."""
    from unittest.mock import MagicMock

    import app.workers.tasks.phase2 as p2

    session = MagicMock()
    session.configure_mock(**{"execute.return_value.scalar_one_or_none.return_value": None})
    ctx = MagicMock()
    ctx.__enter__.return_value = session
    ctx.__exit__.return_value = False

    original = p2.get_sync_db
    try:
        p2.get_sync_db = lambda: ctx
        result = p2.index_alert_opensearch.run(
            {
                "alert_id": "00000000-0000-0000-0000-0000000000aa",
                "tenant_id": "00000000-0000-0000-0000-0000000000bb",
                "correlation_id": "corr-idx",
            }
        )
        assert result["indexing"] == "skipped_alert_not_found"
    finally:
        p2.get_sync_db = original
