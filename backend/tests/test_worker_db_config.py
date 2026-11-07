"""Regression tests for the worker database connection refactor.

Locks in the removal of the hard-coded ``DATABASE_URL`` / private engine from
``app.workers.tasks.ingest_pipeline`` and the explicit synchronous driver
selection in ``app.core.config.Settings.database_url_sync``.

These tests are CI-safe: they never require a database. The import-safety
test runs a subprocess with an unroutable database host and records DBAPI
connection events at the ``Engine`` class level, so a single connection
attempt anywhere in the Celery/task-module import graph fails the test.
Credentials are asserted for preservation but never printed.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

# Settings requires SECRET_KEY at import time; tests never rely on a real one.
os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.db import sync_session

BACKEND_DIR = Path(__file__).resolve().parents[1]

# Unroutable host: any connection attempt during import fails the subprocess.
ISOLATED_ASYNC_URL = (
    "postgresql+asyncpg://probe_user:probe_secret_password@db.invalid:5433/socopilot_probe"
)

# The explicit sync dialect pinned in app.core.config: psycopg2, the sync
# DBAPI actually installed and pinned via requirements.txt
# (psycopg2-binary>=2.9.10) and verified connectable. The generic
# postgresql:// scheme is version-dependent (SQLAlchemy 2.0 default: psycopg2;
# 2.1 default: psycopg 3, whose dialect crashes against SQLAlchemy 2.1.8 on
# first connect), so the working driver is named explicitly.
EXPECTED_SYNC_DRIVER = "postgresql+psycopg2"

_SECRET = os.environ["SECRET_KEY"]


def _settings_with(override: str) -> Settings:
    # pydantic-settings resolves init kwargs by alias (extra="ignore" silently
    # drops field-name kwargs), so the runtime override is passed as DATABASE_URL.
    return Settings(
        SECRET_KEY=_SECRET,
        APP_ENV="test",
        DATABASE_URL=override,
        _env_file=None,
    )


# ---------------------------------------------------------------------------
# Test A — database URL follows runtime configuration
# ---------------------------------------------------------------------------


def test_sync_url_follows_runtime_database_url_configuration():
    parsed = make_url(_settings_with(ISOLATED_ASYNC_URL).database_url_sync)
    assert parsed.drivername == EXPECTED_SYNC_DRIVER
    assert parsed.host == "db.invalid"
    assert parsed.port == 5433
    assert parsed.database == "socopilot_probe"
    assert parsed.username == "probe_user"
    # Credential preserved end-to-end; asserted, never rendered.
    assert parsed.password == "probe_secret_password"


# ---------------------------------------------------------------------------
# Test B — explicit synchronous driver, component preservation, passthrough
# ---------------------------------------------------------------------------


def test_async_url_components_survive_sync_transformation():
    special_password = "p@ss w%rd:/x=?&1"
    url = (
        "postgresql+asyncpg://svc_user:"
        f"{quote(special_password, safe='')}"
        "@db.invalid:5434/socopilot_q?sslmode=require&application_name=worker"
    )
    parsed = make_url(_settings_with(url).database_url_sync)
    assert parsed.drivername == EXPECTED_SYNC_DRIVER
    assert parsed.password == special_password
    assert parsed.port == 5434
    assert parsed.database == "socopilot_q"
    assert dict(parsed.query) == {"sslmode": "require", "application_name": "worker"}


def test_sync_transformation_is_idempotent():
    once = _settings_with(ISOLATED_ASYNC_URL).database_url_sync
    twice = _settings_with(once).database_url_sync
    assert once == twice


def test_non_asyncpg_driver_overrides_pass_through_unchanged():
    for driver in ("postgresql", "postgresql+psycopg", "postgresql+psycopg2"):
        url = f"{driver}://u:p@host.invalid:5435/d"
        assert _settings_with(url).database_url_sync == url


# ---------------------------------------------------------------------------
# Test C — no duplicate ingestion engine (object identity, not grep)
# ---------------------------------------------------------------------------


def test_ingest_pipeline_uses_canonical_engine_and_creates_no_second_engine():
    import app.workers.tasks.ingest_pipeline as ip

    assert not hasattr(ip, "engine")
    assert not hasattr(ip, "SessionLocal")
    assert not hasattr(ip, "DATABASE_URL")

    session = ip.get_db_session()
    try:
        # The session's bind IS the canonical synchronous engine object.
        assert session.get_bind() is sync_session.sync_engine
        assert session.get_bind() is sync_session.SyncSessionLocal.kw["bind"]
    finally:
        session.close()


def test_canonical_engine_has_no_checked_out_connections_at_import_time():
    # Prefork safety: the Celery parent imports the task package before
    # forking pool children. Engines are safe to create pre-fork as long as
    # no DBAPI connection is checked out; pools then create connections
    # lazily per child, and pool_pre_ping revalidates them on checkout.
    assert sync_session.sync_engine.pool.checkedout() == 0


# ---------------------------------------------------------------------------
# Test D — safe task-module imports (genuine clean-import subprocess)
# ---------------------------------------------------------------------------

_SUBPROCESS_SCRIPT = """
import json

from sqlalchemy import event
from sqlalchemy.engine import Engine, make_url

connects = []
event.listen(Engine, "connect", lambda dbapi_conn, record: connects.append(1))

import app.workers.celery_app  # noqa: F401,E402
import app.workers.tasks  # noqa: F401,E402
import app.workers.tasks.ingest_pipeline as ip  # noqa: E402

from app.core.config import get_settings  # noqa: E402

url = make_url(get_settings().database_url_sync)
names = (
    "ingest.capture_raw_event",
    "ingest.process_alert",
    "ingest.enrich_alert",
    "ingest.parse_and_chunk_document_task",
)
print(json.dumps({
    "connects": len(connects),
    "has_own_engine": hasattr(ip, "engine"),
    "sync_driver": url.drivername,
    "sync_host": url.host,
    "sync_port": url.port,
    "registered_tasks": sorted(n for n in names if n in app.workers.celery_app.celery_app.tasks),
}))
"""


def test_task_module_import_is_connection_free_and_config_driven():
    env = dict(os.environ)
    env.update(
        {
            "DATABASE_URL": ISOLATED_ASYNC_URL,
            "SECRET_KEY": _SECRET,
            "APP_ENV": "test",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    result = subprocess.run(
        [sys.executable, "-c", _SUBPROCESS_SCRIPT],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    # Importing the Celery app, the task package, and the ingestion pipeline
    # performed zero DBAPI connections and did not need a reachable database.
    assert payload["connects"] == 0
    assert payload["has_own_engine"] is False
    # The worker path resolves the configured endpoint and explicit driver.
    assert payload["sync_driver"] == EXPECTED_SYNC_DRIVER
    assert payload["sync_host"] == "db.invalid"
    assert payload["sync_port"] == 5433
    # Task names remain exactly as before the refactor.
    assert payload["registered_tasks"] == sorted(
        [
            "ingest.capture_raw_event",
            "ingest.enrich_alert",
            "ingest.parse_and_chunk_document_task",
            "ingest.process_alert",
        ]
    )


# ---------------------------------------------------------------------------
# Test F — task registration and routing contracts unchanged
# ---------------------------------------------------------------------------


def test_task_registration_names_and_routes_unchanged():
    from app.workers.celery_app import celery_app

    expected_names = {
        "ingest.capture_raw_event",
        "ingest.process_alert",
        "ingest.enrich_alert",
        "ingest.parse_and_chunk_document_task",
    }
    assert expected_names <= set(celery_app.tasks.keys())

    routes = celery_app.conf.task_routes
    assert "app.workers.tasks.enrichment.*" in routes
    assert "app.workers.tasks.phase2.*" in routes
    assert "app.workers.tasks.ingest.*" in routes
