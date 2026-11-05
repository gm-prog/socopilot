"""Post-ingest pipeline — dispatched only after the core ingest commit.

Chain (processing queue): dispatch_enrichment_jobs -> generate_copilot_summary_task
Group  (per-task routes): index_alert_opensearch -> enrichment queue
                          generate_alert_embedding -> processing queue

IOC extraction is intentionally NOT a post-ingest stage: the core pipeline
(``app.workers.tasks.ingest`` + ``app.services.v2_persist``) already extracts
and persists IOCs idempotently in the same transaction as the alert.

Routing note: no explicit ``queue=`` override is passed to apply_async, so
Celery resolves each task's destination from ``task_routes`` in
``app/workers/celery_app.py`` (``phase2.*`` -> processing;
``phase2.index_alert_opensearch`` -> enrichment). Per Celery routing rules,
an explicit queue argument would take precedence over task_routes and would
silently redirect the indexing task away from worker-enrichment.
"""

from celery import chain, group

from app.workers.tasks.phase2 import (
    dispatch_enrichment_jobs,
    generate_alert_embedding,
    generate_copilot_summary_task,
    index_alert_opensearch,
)


def post_ingest_header(
    alert_id: str,
    tenant_id: str,
    correlation_id: str,
    raw_event_id: str | None = None,
) -> dict[str, str | None]:
    """Stable argument schema for every post-ingest task."""
    return {
        "alert_id": alert_id,
        "tenant_id": tenant_id,
        "correlation_id": correlation_id,
        "raw_event_id": raw_event_id,
    }


def build_post_ingest_signatures(
    alert_id: str,
    tenant_id: str,
    correlation_id: str,
    raw_event_id: str | None = None,
) -> tuple:
    """Build (main_chain, parallel_group) signatures without publishing.

    Exposed separately so tests can assert the exact task composition and
    routing before anything is sent to the broker.
    """
    header = post_ingest_header(alert_id, tenant_id, correlation_id, raw_event_id)
    main_chain = chain(
        dispatch_enrichment_jobs.s(header),
        generate_copilot_summary_task.s(),
    )
    parallel = group(
        index_alert_opensearch.s(header),
        generate_alert_embedding.s(header),
    )
    return main_chain, parallel


def dispatch_post_ingest_pipeline(
    alert_id: str,
    tenant_id: str,
    correlation_id: str,
    raw_event_id: str | None = None,
) -> None:
    """Publish the post-ingest chain and parallel group.

    Raises on broker failure so the caller (core ingest task) can record a
    ``post_ingest_dispatch`` failure without touching the already-committed
    core state.
    """
    main_chain, parallel = build_post_ingest_signatures(
        alert_id, tenant_id, correlation_id, raw_event_id
    )
    # Deliberately NO queue= override: task_routes must decide destinations.
    main_chain.apply_async()
    parallel.apply_async()
