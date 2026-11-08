"""Prometheus metrics for SOCoPilot pipelines."""

from prometheus_client import Counter, Gauge, Histogram

INGEST_LATENCY = Histogram(
    "socopilot_ingest_latency_seconds",
    "Ingest pipeline end-to-end latency",
    ["stage"],
)

QUEUE_LATENCY = Histogram(
    "socopilot_queue_latency_seconds",
    "Celery queue wait/processing latency",
    ["queue"],
)

DEDUP_HITS = Counter(
    "socopilot_dedup_hits_total",
    "Dedup duplicate detections",
)

DEDUP_CREATES = Counter(
    "socopilot_dedup_creates_total",
    "New unique alerts created",
)

ENRICHMENT_LATENCY = Histogram(
    "socopilot_enrichment_latency_seconds",
    "Enrichment provider latency",
    ["provider"],
)

PROVIDER_FAILURES = Counter(
    "socopilot_provider_failures_total",
    "Threat intel provider failures",
    ["provider"],
)

EXTRACTION_COUNT = Counter(
    "socopilot_extraction_iocs_total",
    "IOCs extracted",
    ["ioc_type"],
)

OPENSEARCH_INDEX_LATENCY = Histogram(
    "socopilot_opensearch_index_latency_seconds",
    "OpenSearch document indexing latency",
)

EMBEDDING_LATENCY = Histogram(
    "socopilot_embedding_latency_seconds",
    "Semantic embedding generation latency",
)

DLQ_ENTRIES = Counter(
    "socopilot_dlq_entries_total",
    "Dead letter queue entries",
    ["stage"],
)

ENRICHMENT_LEASES_RELEASED = Counter(
    "socopilot_enrichment_leases_released_total",
    "Expired enrichment worker claim leases released by reconciliation",
)

ENRICHMENT_OUTBOX_EXHAUSTED = Counter(
    "socopilot_enrichment_outbox_exhausted_total",
    "Enrichment dispatch outbox rows marked exhausted by reconciliation",
)

ENRICHMENT_OUTBOX_REDRIVES = Counter(
    "socopilot_enrichment_outbox_redrives_total",
    "Operator-initiated redrives of exhausted enrichment outbox rows",
    ["outcome"],
)

ENRICHMENT_OUTBOX_STALE_PUBLISHERS = Counter(
    "socopilot_enrichment_outbox_stale_publishers_total",
    "Publisher outcome writes refused because the publish claim token no longer matches",
)

ENRICHMENT_PROVIDER_RETRIES_SCHEDULED = Counter(
    "socopilot_enrichment_provider_retries_scheduled_total",
    "Durable provider retry dispatches created in the outbox",
)

ENRICHMENT_PROVIDER_RETRY_CEILING = Counter(
    "socopilot_enrichment_provider_retry_ceiling_total",
    "Provider attempts that reached the retry ceiling (terminal error, no further dispatch)",
)

ENRICHMENT_OUTBOX_PUBLISHED = Counter(
    "socopilot_enrichment_outbox_published_total",
    "Outbox rows successfully marked published by a fenced publisher",
)

ENRICHMENT_OUTBOX_PUBLISH_FAILURES = Counter(
    "socopilot_enrichment_outbox_publish_failures_total",
    "Outbox rows whose fenced publisher recorded a broker publish failure",
)

ENRICHMENT_STALE_DELIVERY_RECOVERED = Counter(
    "socopilot_enrichment_stale_delivery_recovered_total",
    "Stale published deliveries re-dispatched for still-pending jobs",
)

ENRICHMENT_STALE_DELIVERY_CEILING = Counter(
    "socopilot_enrichment_stale_delivery_ceiling_total",
    "Jobs that reached the stale-delivery redispatch ceiling (needs operator)",
)

ENRICHMENT_WORKER_LOSS_CEILING = Counter(
    "socopilot_enrichment_worker_loss_ceiling_total",
    "Jobs that reached the worker-loss re-arm ceiling (needs operator)",
)

ENRICHMENT_OUTBOX_BACKLOG = Gauge(
    "socopilot_enrichment_outbox_pending_backlog",
    "Open (pending) enrichment dispatch outbox rows, as seen by the last sweep",
)

ENRICHMENT_OUTBOX_OLDEST_DUE_SECONDS = Gauge(
    "socopilot_enrichment_outbox_oldest_due_seconds",
    "Age of the oldest due open outbox row in seconds, as seen by the last sweep",
)
