"""Session-lifecycle tests for the canonical worker database factory.

Requires ``TEST_DATABASE_URL`` pointing at a disposable PostgreSQL **and**
the runtime configuration (``DATABASE_URL`` override or ``POSTGRES_*``
variables) aimed at the same database, because the engine under test is the
canonical one from ``app.db.sync_session`` bound from runtime settings.

No persistent schema is created or modified: every write in this module
targets a session-scoped TEMP table that PostgreSQL drops automatically
when the database session ends.
"""

import os

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason=(
            "requires TEST_DATABASE_URL (disposable PostgreSQL) with the runtime "
            "DATABASE_URL/POSTGRES_* settings aimed at the same database"
        ),
    )
]

from app.core.config import get_settings
from app.db.sync_session import get_sync_db, sync_engine
from app.workers.tasks.ingest_pipeline import get_db_session


def _require_runtime_targets_test_database() -> None:
    runtime = make_url(get_settings().database_url_sync)
    test = make_url(os.environ["TEST_DATABASE_URL"])
    assert (runtime.host, runtime.port, runtime.database) == (
        test.host,
        test.port,
        test.database,
    ), (
        "runtime sync URL "
        f"{runtime.render_as_string(hide_password=True)} does not target the "
        "test database "
        f"{test.render_as_string(hide_password=True)}"
    )


def test_get_db_session_binds_canonical_engine_and_connects():
    _require_runtime_targets_test_database()
    session = get_db_session()
    try:
        assert session.get_bind() is sync_engine
        assert session.execute(text("SELECT 1")).scalar_one() == 1
    finally:
        session.close()


def test_session_commits_rolls_back_and_closes_on_canonical_factory():
    _require_runtime_targets_test_database()
    session = get_db_session()
    try:
        session.execute(text("CREATE TEMP TABLE probe_lifecycle (id int)"))
        session.execute(text("INSERT INTO probe_lifecycle VALUES (1)"))
        session.commit()
        # Committed: visible on this (still open) session's connection.
        assert session.execute(text("SELECT count(*) FROM probe_lifecycle")).scalar_one() == 1

        session.execute(text("INSERT INTO probe_lifecycle VALUES (2)"))
        session.rollback()
        # Rolled back: only the committed row remains.
        assert session.execute(text("SELECT count(*) FROM probe_lifecycle")).scalar_one() == 1
    finally:
        session.close()
    # close() returned the DBAPI connection to the pool.
    assert sync_engine.pool.checkedout() == 0


def test_get_sync_db_commits_on_success_and_rolls_back_on_exception(monkeypatch):
    """The shared context-manager contract is unchanged by the refactor."""
    _require_runtime_targets_test_database()
    calls = []
    real_commit, real_rollback, real_close = Session.commit, Session.rollback, Session.close

    def recording(name, real):
        def wrapper(session_self, *args, **kwargs):
            calls.append(name)
            return real(session_self, *args, **kwargs)

        return wrapper

    monkeypatch.setattr(Session, "commit", recording("commit", real_commit))
    monkeypatch.setattr(Session, "rollback", recording("rollback", real_rollback))
    monkeypatch.setattr(Session, "close", recording("close", real_close))

    with get_sync_db() as session:
        assert session.execute(text("SELECT 1")).scalar_one() == 1
    assert calls == ["commit", "close"]

    calls.clear()
    with pytest.raises(RuntimeError, match="boom"), get_sync_db() as session:
        assert session.execute(text("SELECT 1")).scalar_one() == 1
        raise RuntimeError("boom")
    assert calls == ["rollback", "close"]
