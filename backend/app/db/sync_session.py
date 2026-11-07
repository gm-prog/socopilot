"""Synchronous database session management.

Use this module only from Celery tasks and other synchronous worker contexts.
FastAPI routes and async services must use app.db.session instead.
"""

from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

settings = get_settings()

sync_engine = create_engine(
    settings.database_url_sync,
    pool_pre_ping=True,
)

SyncSessionLocal = sessionmaker(bind=sync_engine, autocommit=False, autoflush=False)

# Session factory for worker tasks that manage their own transaction
# boundaries (manual commit, finally: close — e.g. the ingestion pipeline).
# It preserves those tasks' historical session behavior exactly
# (expire_on_commit=False, default autoflush=True) while binding to the SAME
# canonical engine: one engine, two deliberate session policies. Tasks using
# the get_sync_db() context manager keep the strict canonical factory above
# (expire_on_commit=True, autoflush=False).
WorkerSyncSessionLocal = sessionmaker(
    bind=sync_engine,
    autocommit=False,
    autoflush=True,
    expire_on_commit=False,
)


@contextmanager
def get_sync_db() -> Generator[Session, None, None]:
    session = SyncSessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
