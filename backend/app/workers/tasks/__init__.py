"""Celery task modules — import submodules for autodiscovery."""

# Registers the worker_process_init hook that disposes the inherited
# synchronous-engine pool inside each forked Celery child (prefork safety).
from app.workers import worker_db_lifecycle  # noqa: F401
from app.workers.tasks import enrichment, health, ingest, ingest_pipeline, phase2  # noqa: F401

__all__ = ["enrichment", "health", "ingest", "ingest_pipeline", "phase2"]
from app.workers.tasks.ingest_pipeline import capture_raw_event
