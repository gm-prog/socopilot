"""Celery worker lifecycle hook for the canonical synchronous engine.

SQLAlchemy connection pools are not fork-safe: a DBAPI connection that the
Celery parent process checked into its pool before forking can be silently
reused by a forked pool child (verified empirically with SQLAlchemy 2.1.8:
a forked child checkout returned the SAME PostgreSQL backend pid as the
parent, i.e. the inherited socket was reused). SQLAlchemy's multiprocessing
guidance therefore requires each forked child to dispose engines inherited
from its parent, and Celery exposes ``worker_process_init`` — dispatched in
each pool child right after the fork — for exactly this purpose.

``sync_engine.dispose(close=False)`` replaces the child's connection pool
without closing the parent-owned file descriptors, performs no I/O (it is
safe to call in the forked child, before any blocking work), and leaves
solo-pool workers unaffected: there the hook runs in the worker process
itself, where the pool holds no connections at bootstrap and disposal is a
lazy no-op. The async API engine is deliberately not touched here.

Importing the task package performs zero DBAPI connections (proven by
``tests/test_worker_db_config.py``), so the parent pool is empty at fork
time in the normal case; this hook is the required defense-in-depth that
keeps a stray parent-side connection from crossing the process boundary.
"""

from celery.signals import worker_process_init

from app.core.logging import get_logger
from app.db.sync_session import sync_engine

logger = get_logger(__name__)


@worker_process_init.connect
def reset_sync_engine_for_forked_child(**_):
    """Replace the inherited connection pool inside each forked worker child."""
    sync_engine.dispose(close=False)
    logger.info("worker_child_sync_engine_disposed")
