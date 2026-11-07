"""Session-lifecycle and prefork tests for the canonical worker DB factory.

Requires ``TEST_DATABASE_URL`` pointing at a disposable PostgreSQL **and**
the runtime configuration (``DATABASE_URL`` override or ``POSTGRES_*``
variables) aimed at the same database, because the engine under test is the
canonical one from ``app.db.sync_session`` bound from runtime settings.

No persistent schema is created: every scratch table this module uses is
dropped in ``finally`` blocks and its absence re-verified, so the database
is left exactly as found. No migrations are run.

The fork test is a genuine multiprocessing demonstration (not a mock): the
parent process checks a real connection into the pool, a child process is
forked, and the child must obtain a FRESH backend connection (proven by a
different ``pg_backend_pid()``), i.e. the parent's pooled DBAPI connection
is not reused across the process boundary.
"""

import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason=(
            "requires TEST_DATABASE_URL (disposable PostgreSQL) with the runtime "
            "DATABASE_URL/POSTGRES_* settings aimed at the same database"
        ),
    )
]

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.sync_session import (
    get_sync_db,
    sync_engine,
)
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


# ---------------------------------------------------------------------------
# Canonical binding and real connection through the worker factory
# ---------------------------------------------------------------------------


def test_get_db_session_binds_canonical_engine_and_connects():
    _require_runtime_targets_test_database()
    session = get_db_session()
    try:
        assert session.get_bind() is sync_engine
        assert session.execute(text("SELECT 1")).scalar_one() == 1
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Worker factory behavioral coverage (expire_on_commit=False, autoflush=True)
# ---------------------------------------------------------------------------


def test_worker_factory_autoflushes_pending_state_into_queries():
    """Preserved historical worker behavior: pending ORM state is flushed
    before Query execution (autoflush=True), unlike the strict canonical
    factory used by get_sync_db() consumers."""
    _require_runtime_targets_test_database()
    from sqlalchemy import Column, Integer, MetaData, Table, func, select
    from sqlalchemy.orm import registry

    suffix = uuid.uuid4().hex[:8]
    table_name = f"probe_autoflush_{suffix}"
    metadata = MetaData()
    probe_table = Table(
        table_name,
        metadata,
        Column("id", Integer, primary_key=True),
    )

    class Probe:
        pass

    registry().map_imperatively(Probe, probe_table)

    session = get_db_session()
    try:
        session.execute(text(f"CREATE TEMP TABLE {table_name} (id int)"))
        probe = Probe()
        probe.id = 1  # explicit PK: the scratch table has no sequence
        session.add(probe)
        # No explicit flush: the count below must see the pending insert
        # because the worker factory preserves autoflush=True.
        seen = session.execute(select(func.count()).select_from(probe_table)).scalar_one()
        assert seen == 1
    finally:
        session.close()


def test_worker_factory_does_not_expire_instances_on_commit():
    """Preserved historical worker behavior: after commit, a persisted
    instance's attributes remain accessible WITHOUT a refresh SELECT
    (expire_on_commit=False). The strict canonical factory would expire the
    instance and emit a SELECT here."""
    _require_runtime_targets_test_database()
    from sqlalchemy import Column, Integer, MetaData, Table, event, func, select
    from sqlalchemy.orm import registry

    suffix = uuid.uuid4().hex[:8]
    table_name = f"probe_expire_{suffix}"
    metadata = MetaData()
    probe_table = Table(
        table_name,
        metadata,
        Column("id", Integer, primary_key=True),
    )

    class Probe:
        pass

    registry().map_imperatively(Probe, probe_table)

    session = get_db_session()
    statements: list[str] = []

    def _record(statements_ctx, *args, **kwargs):
        statements.append(str(statements_ctx[0])[:60])

    try:
        session.execute(text(f"CREATE TEMP TABLE {table_name} (id int)"))
        probe = Probe()
        probe.id = 1  # explicit PK: the scratch table has no sequence
        session.add(probe)
        session.commit()

        statements.clear()
        event.listen(sync_engine, "before_cursor_execute", _record)
        try:
            value = probe.id  # must NOT trigger a refresh SELECT
            assert value is not None
        finally:
            event.remove(sync_engine, "before_cursor_execute", _record)
        assert statements == [], (
            f"attribute access after commit issued SQL: {statements}"
        )
        # Sanity: the instance is genuinely persisted.
        assert session.execute(
            select(func.count()).select_from(probe_table)
        ).scalar_one() == 1
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Manual-boundary lifecycle on the canonical engine (commit/rollback/close)
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# §6 strengthened rollback test: a real write is rolled back and a fresh
# session observes its absence. Uses a named scratch table (not TEMP,
# because TEMP tables are per-connection and invisible to the fresh
# session) and drops it in finally, re-verifying absence.
# ---------------------------------------------------------------------------


def test_exception_rolls_back_real_write_and_fresh_session_sees_no_row():
    _require_runtime_targets_test_database()
    suffix = uuid.uuid4().hex[:8]
    table = f"probe_rb_{suffix}"

    # Setup on its own connection/transaction: the scratch table exists
    # BEFORE the exercised session starts.
    # Deliberately derived from the runtime-mapped sync URL (explicit
    # psycopg2 dialect), never from the raw generic TEST_DATABASE_URL string
    # whose implicit driver resolution is SQLAlchemy-version-dependent.
    setup_engine = create_engine(get_settings().database_url_sync)
    try:
        with setup_engine.begin() as conn:
            conn.execute(text(f"CREATE TABLE {table} (id int)"))
        try:
            with pytest.raises(RuntimeError, match="abort before commit"), get_sync_db() as s:
                s.execute(text(f"INSERT INTO {table} VALUES (42)"))
                # Uncommitted write is visible inside the transaction.
                assert s.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 1
                raise RuntimeError("abort before commit")

            # Fresh session: the rolled-back write must be absent.
            with get_sync_db() as fresh:
                assert fresh.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0
        finally:
            with setup_engine.begin() as conn:
                conn.execute(text(f"DROP TABLE {table}"))

        # No persistent schema changes remain.
        with setup_engine.connect() as conn:
            leftover = conn.execute(
                text(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_name = :t"
                ),
                {"t": table},
            ).scalar_one()
        assert leftover == 0
        assert sync_engine.pool.checkedout() == 0
    finally:
        setup_engine.dispose()


# ---------------------------------------------------------------------------
# §7 genuine prefork demonstration: a parent-side pooled connection must not
# be reused by a forked child. The child proves it obtained a FRESH backend
# connection by comparing pg_backend_pid() with the parent's.
# ---------------------------------------------------------------------------


def test_forked_child_pool_reset_hook_yields_fresh_connection():
    """Genuine fork demonstration of the worker_process_init reset hook.

    SQLAlchemy 2.1.8 does NOT invalidate a parent's pooled DBAPI connection
    when a forked child checks it out (verified: the child reused the same
    PostgreSQL backend pid). The hook registered in
    app.workers.worker_db_lifecycle — the same function Celery dispatches in
    every prefork pool child via worker_process_init — must therefore
    replace the child's pool so the forked child obtains a FRESH backend
    connection. This test forks a real child, runs that exact function, and
    proves both the pool-object replacement and a different pg_backend_pid.
    """
    _require_runtime_targets_test_database()
    from app.workers.worker_db_lifecycle import reset_sync_engine_for_forked_child

    parent_session = get_db_session()
    parent_backend_pid = parent_session.execute(
        text("SELECT pg_backend_pid()")
    ).scalar_one()
    parent_session.close()
    assert sync_engine.pool.checkedout() == 0
    parent_pool = sync_engine.pool

    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:  # child — exactly what a prefork pool child executes
        code = 1
        try:
            reset_sync_engine_for_forked_child()
            assert sync_engine.pool is not parent_pool, "pool was not replaced"
            session = get_db_session()
            child_backend_pid = session.execute(
                text("SELECT pg_backend_pid()")
            ).scalar_one()
            session.close()
            os.write(write_fd, b"OK:%d" % child_backend_pid)
            code = 0
        except Exception as exc:  # noqa: BLE001  # pragma: no cover - via pipe
            os.write(write_fd, b"ERR:" + str(exc).encode()[:200])
        finally:
            os._exit(code)

    os.close(write_fd)
    chunks = []
    while True:
        chunk = os.read(read_fd, 256)
        if not chunk:
            break
        chunks.append(chunk)
    os.close(read_fd)
    _, child_status = os.waitpid(pid, 0)
    payload = b"".join(chunks)

    assert child_status == 0, f"child exited abnormally: {child_status}"
    assert payload.startswith(b"OK:"), f"child failed: {payload!r}"
    child_backend_pid = int(payload.split(b":", 1)[1])
    # The child ran on a FRESH backend connection: the parent's pooled
    # DBAPI connection did not cross the process boundary.
    assert child_backend_pid != parent_backend_pid
    # Parent pool is still healthy and fully returned after the child exits.
    parent_session2 = get_db_session()
    try:
        assert parent_session2.execute(text("SELECT 1")).scalar_one() == 1
    finally:
        parent_session2.close()
    assert sync_engine.pool.checkedout() == 0
