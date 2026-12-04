"""These tests require neither a database nor the application test fixtures."""

import subprocess
import sys
from types import SimpleNamespace

import pytest

from test_support.enrichment_guard import postgres_target, require_runtime_targets_test_database

A = "postgresql://user:secret@server:5432/db"
ENV = ("PGHOST", "PGHOSTADDR", "PGPORT", "PGDATABASE", "PGSERVICE", "PGSERVICEFILE")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP", "1")


def guard(monkeypatch, runtime=A, test=A, app_env="test"):
    monkeypatch.setenv("TEST_DATABASE_URL", test)
    return require_runtime_targets_test_database(
        SimpleNamespace(app_env=app_env, database_url_sync=runtime)
    )


@pytest.mark.parametrize(
    "runtime,test",
    [
        ("postgresql:///postgres?host=/tmp/one", "postgresql:///postgres?host=/tmp/two"),
        (A, "postgresql://user:secret@other:5432/db"),
        (A + "?hostaddr=127.0.0.1", A + "?hostaddr=127.0.0.2"),
        (A, "postgresql://user:secret@server:5433/db"),
        (A, "postgresql://user:secret@server:5432/other"),
    ],
)
def test_mismatch(monkeypatch, runtime, test):
    with pytest.raises(RuntimeError, match="does not target"):
        guard(monkeypatch, runtime, test)


def test_socket_query_identical(monkeypatch):
    assert (
        guard(
            monkeypatch,
            "postgresql:///postgres?host=/tmp/example-socket&port=5433",
            "postgresql+psycopg2:///postgres?host=/tmp/example-socket&port=5433",
        )
        is None
    )


def test_query_database_and_default_port(monkeypatch):
    assert guard(monkeypatch, "postgresql://server?dbname=db", A) is None


def test_socket_normalization(monkeypatch):
    assert (
        guard(
            monkeypatch,
            "postgresql:///postgres?host=/tmp/foo/../example-socket",
            "postgresql:///postgres?host=/tmp/example-socket",
        )
        is None
    )


def test_never_creates_engine_or_session(monkeypatch):
    import sqlalchemy
    import sqlalchemy.orm

    def forbidden(*args, **kwargs):
        raise AssertionError("guard must not create database objects")

    monkeypatch.setattr(sqlalchemy, "create_engine", forbidden)
    monkeypatch.setattr(sqlalchemy.orm, "Session", forbidden)
    assert guard(monkeypatch) is None
    with pytest.raises(RuntimeError):
        guard(monkeypatch, test="postgresql://server/other")


def test_invalid_url_error_redacted():
    with pytest.raises(ValueError) as exc:
        postgres_target("not-a-url-password-secret")
    assert "secret" not in str(exc.value)


def test_drivers_differ(monkeypatch):
    assert guard(monkeypatch, A, A.replace("postgresql://", "postgresql+psycopg2://")) is None


@pytest.mark.parametrize(
    "url",
    [
        A + "?host=server&host=other",
        A + "?host=server,other",
        A + "?port=5432&port=5432",
        A + "?service=example",
        A + "?servicefile=/tmp/services",
        "postgresql:///db",
        A + "?host=other",
        A + "?dbname=other",
        A + "?port=5433",
        A + "?hostaddr=bad",
    ],
)
def test_unsupported(url):
    with pytest.raises(ValueError, match="unsupported or ambiguous"):
        postgres_target(url)


@pytest.mark.parametrize("name", ENV)
def test_pg_environment_refused(monkeypatch, name):
    monkeypatch.setenv(name, "anything")
    with pytest.raises(ValueError, match="unsupported or ambiguous"):
        postgres_target(A)


def test_secrets_not_exposed(monkeypatch):
    with pytest.raises(RuntimeError) as exc:
        guard(monkeypatch, A + "?service=secret-service")
    assert "secret" not in str(exc.value) and "postgresql" not in str(exc.value)


def test_environment_refused(monkeypatch):
    with pytest.raises(RuntimeError, match="APP_ENV=test"):
        guard(monkeypatch, app_env="production")


@pytest.mark.parametrize("value", [None, "", "0", "true", "yes"])
def test_opt_in_refused(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP")
    else:
        monkeypatch.setenv("SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP", value)
    with pytest.raises(RuntimeError, match="SOCOPILOT_ALLOW_GLOBAL"):
        guard(monkeypatch)


@pytest.mark.parametrize("case", ["environment", "optin", "target"])
def test_optimized_subprocess(case):
    code = """
import os, sys
from types import SimpleNamespace
from test_support.enrichment_guard import require_runtime_targets_test_database
for key in ("PGHOST", "PGHOSTADDR", "PGPORT", "PGDATABASE", "PGSERVICE", "PGSERVICEFILE"):
    os.environ.pop(key, None)
os.environ["TEST_DATABASE_URL"] = "postgresql://u:p@host/db"
os.environ["SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP"] = "1" if sys.argv[1] != "optin" else "0"
s = SimpleNamespace(app_env="production" if sys.argv[1] == "environment" else "test", database_url_sync="postgresql://u:p@host/other" if sys.argv[1] == "target" else "postgresql://u:p@host/db")
try:
    require_runtime_targets_test_database(s)
except RuntimeError as exc:
    expected = {"environment": "APP_ENV=test", "optin": "SOCOPILOT_ALLOW_GLOBAL", "target": "does not target"}[sys.argv[1]]
    if expected not in str(exc):
        sys.exit(8)
    print("REFUSED")
    sys.exit(0)
sys.exit(7)
"""
    result = subprocess.run(
        [sys.executable, "-O", "-c", code, case], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "REFUSED"
