"""Fail-closed target checks for tests that perform global enrichment cleanup.

Matching targets is necessary, not sufficient: operators must still supply a
*dedicated disposable* database. This deliberately supports a conservative
subset of libpq rather than guessing at environment or service resolution.
"""

import ipaddress
import os

from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

_TARGET_ENV = ("PGHOST", "PGHOSTADDR", "PGPORT", "PGDATABASE", "PGSERVICE", "PGSERVICEFILE")
_TARGET_KEYS = {"host", "hostaddr", "port", "dbname"}
# Non-target parameters known not to change the endpoint or database.
_SAFE_KEYS = {"sslmode", "sslrootcert", "sslcert", "sslkey", "connect_timeout", "application_name"}


def postgres_target(value: str) -> tuple:
    """Return an unambiguous, explicit target or refuse without disclosing it."""
    try:
        if any(os.environ.get(name) for name in _TARGET_ENV):
            raise ValueError
        url = make_url(value)
        if url.get_backend_name() not in {"postgresql", "postgres"}:
            raise ValueError
        query = url.normalized_query
        if set(query) - _TARGET_KEYS - _SAFE_KEYS:
            raise ValueError
        if any(len(values) != 1 or not values[0] for values in query.values()):
            raise ValueError
        q = {key: values[0] for key, values in query.items()}

        # SQLAlchemy/driver precedence differs. Reject conflicting sources.
        def merge(first, second):
            if first is not None and second is not None and str(first) != str(second):
                raise ValueError
            return first if first is not None else second

        host = merge(url.host, q.get("host"))
        database = merge(url.database, q.get("dbname"))
        port = merge(url.port, q.get("port"))
        hostaddr = q.get("hostaddr")
        if not database or "=" in database or not (host or hostaddr):
            raise ValueError
        if any("," in str(item) for item in (host, hostaddr, port, database) if item is not None):
            raise ValueError
        # PostgreSQL's documented default port is fixed, unlike its default host/database.
        port = int(port) if port is not None else 5432
        if not 1 <= port <= 65535:
            raise ValueError
        if hostaddr:
            hostaddr = str(ipaddress.ip_address(hostaddr))
        if host and host.startswith("/"):
            if hostaddr:
                raise ValueError
            return ("socket", os.path.realpath(host), port, database)
        if host and ("/" in host or "\\" in host):
            raise ValueError
        return ("tcp", host.lower() if host else None, hostaddr, port, database)
    except (TypeError, ValueError, AttributeError, KeyError, SQLAlchemyError):
        raise ValueError("unsupported or ambiguous PostgreSQL target") from None


def require_runtime_targets_test_database(settings) -> None:
    """Guard destructive cleanup; never log URLs or credentials."""
    if settings.app_env != "test":
        raise RuntimeError("enrichment recovery tests require APP_ENV=test")
    if os.environ.get("SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP") != "1":
        raise RuntimeError(
            "global cleanup requires SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP=1"
        )
    try:
        runtime = postgres_target(settings.database_url_sync)
        test = postgres_target(os.environ["TEST_DATABASE_URL"])
    except Exception:  # noqa: BLE001 - settings/URL errors may contain credentials
        raise RuntimeError("unsupported or ambiguous PostgreSQL target; refusing cleanup") from None
    if runtime != test:
        raise RuntimeError("runtime does not target the test database; refusing cleanup")
