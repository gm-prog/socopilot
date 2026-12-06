"""Workspace-qualified login regression suite -- database-backed, two tenants.

Proves tenant isolation of ``POST /api/v1/auth/login`` against a real
PostgreSQL with real tenant/user rows (same email in two workspaces):

* the same email authenticates per workspace with that workspace's password;
* returned access tokens carry the selected tenant's ``sub``/``tenant_id``/`role``
  claims, validated with the project's signed-token helper;
* a workspace cannot be used with the other workspace's password;
* unknown workspace, unknown email in a real workspace, wrong password and
  inactive account answer identically (401 + generic detail) -- no workspace
  or account enumeration;
* a missing workspace field is schema-rejected (422) and never falls back to a
  global lookup;
* the refresh cookie keeps its established attributes and ``/auth/refresh``
  resolves the same tenant.

Disposable-PostgreSQL harness (the pattern established by the P0 security
suite on the integration line):

* ``TEST_DATABASE_URL``       -- ``postgresql://...`` (sync, psycopg2), used
  for seeding and schema management.
* ``TEST_DATABASE_URL_ASYNC`` -- optional ``postgresql+asyncpg://...`` for the
  same database; derived from ``TEST_DATABASE_URL`` when absent.

The tables under test (tenants, users) are created from ORM metadata so this
suite is self-contained: it does not replay the alembic chain and does not
require the pgvector extension, neither of which the login contract touches.

Skipped when ``TEST_DATABASE_URL`` is absent -- but never silently in a gate
run: any CI step that supplies the variable must fail the build if this module
is skipped rather than run.
"""

import os
from uuid import uuid4

import pytest

os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="requires TEST_DATABASE_URL (disposable PostgreSQL)",
    ),
]


def _async_url() -> str:
    """Asyncpg URL for the same database as TEST_DATABASE_URL."""
    explicit = os.environ.get("TEST_DATABASE_URL_ASYNC")
    if explicit:
        return explicit
    base = os.environ["TEST_DATABASE_URL"]
    for sync_scheme in ("postgresql://", "postgresql+psycopg2://"):
        if base.startswith(sync_scheme):
            return base.replace(sync_scheme, "postgresql+asyncpg://", 1)
    raise RuntimeError(
        "cannot derive an async URL from TEST_DATABASE_URL; set TEST_DATABASE_URL_ASYNC"
    )


# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def schema():
    """Create the tables under test in the disposable database, then drop them."""
    from sqlalchemy import create_engine

    from app.db.base import Base
    from app.db.models.tenant import Tenant
    from app.db.models.user import User

    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    tables = [Tenant.__table__, User.__table__]
    Base.metadata.create_all(engine, tables=tables)
    yield engine
    Base.metadata.drop_all(engine, tables=list(reversed(tables)))
    engine.dispose()


@pytest.fixture(scope="module")
def seed(schema):
    """Two tenants sharing one email address, plus one inactive account."""
    from sqlalchemy.orm import sessionmaker

    from app.core.security import get_password_hash
    from app.db.models.tenant import Tenant
    from app.db.models.user import User

    Session = sessionmaker(bind=schema, expire_on_commit=False)

    tenant_a, tenant_b = uuid4(), uuid4()
    user_a, user_b, user_inactive = uuid4(), uuid4(), uuid4()
    tenant_a_name = f"ws-a-{uuid4().hex[:8]}"
    tenant_b_name = f"ws-b-{uuid4().hex[:8]}"
    shared_email = f"shared-{uuid4().hex[:8]}@example.com"
    inactive_email = f"inactive-{uuid4().hex[:8]}@example.com"
    password_a = "PasswordA123!"
    password_b = "PasswordB123!"
    password_inactive = "PasswordI123!"

    with Session() as s:
        s.add(Tenant(id=tenant_a, name=tenant_a_name))
        s.add(Tenant(id=tenant_b, name=tenant_b_name))
        s.flush()

        s.add(
            User(
                id=user_a,
                tenant_id=tenant_a,
                email=shared_email,
                hashed_password=get_password_hash(password_a),
                role="analyst",
                is_active=True,
            )
        )
        s.add(
            User(
                id=user_b,
                tenant_id=tenant_b,
                email=shared_email,
                hashed_password=get_password_hash(password_b),
                role="lead",
                is_active=True,
            )
        )
        s.add(
            User(
                id=user_inactive,
                tenant_id=tenant_a,
                email=inactive_email,
                hashed_password=get_password_hash(password_inactive),
                role="analyst",
                is_active=False,
            )
        )
        s.commit()

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "user_a": user_a,
        "user_b": user_b,
        "user_inactive": user_inactive,
        "tenant_a_name": tenant_a_name,
        "tenant_b_name": tenant_b_name,
        "shared_email": shared_email,
        "inactive_email": inactive_email,
        "password_a": password_a,
        "password_b": password_b,
        "password_inactive": password_inactive,
    }


@pytest.fixture
async def make_client(schema):
    """Build an AsyncClient whose DB sessions are bound to the disposable
    database. ``get_db`` mirrors ``app.db.session.get_db`` (commit on success);
    no authentication dependency is overridden -- login and refresh must run
    their real lookups."""
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.dependencies import get_db
    from app.main import app

    engine = create_async_engine(_async_url())
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
    clients = []

    def _make():
        async def override_db():
            async with SessionLocal() as session:
                yield session
                await session.commit()

        app.dependency_overrides[get_db] = override_db
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        clients.append(client)
        return client

    yield _make

    for c in clients:
        await c.aclose()
    app.dependency_overrides.clear()
    await engine.dispose()


def _login_payload(workspace, email, password):
    return {"tenant_name": workspace, "email": email, "password": password}


# --------------------------------------------------------------------------
# 1-3. same email, per-workspace authentication
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_same_email_authenticates_in_both_workspaces(make_client, seed):
    client = make_client()

    resp_a = await client.post(
        "/api/v1/auth/login",
        json=_login_payload(seed["tenant_a_name"], seed["shared_email"], seed["password_a"]),
    )
    resp_b = await client.post(
        "/api/v1/auth/login",
        json=_login_payload(seed["tenant_b_name"], seed["shared_email"], seed["password_b"]),
    )

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200
    assert resp_a.json()["access_token"]
    assert resp_b.json()["access_token"]


@pytest.mark.asyncio
async def test_access_token_claims_match_selected_tenant(make_client, seed):
    from app.core.security import validate_access_token

    client = make_client()

    resp_a = await client.post(
        "/api/v1/auth/login",
        json=_login_payload(seed["tenant_a_name"], seed["shared_email"], seed["password_a"]),
    )
    resp_b = await client.post(
        "/api/v1/auth/login",
        json=_login_payload(seed["tenant_b_name"], seed["shared_email"], seed["password_b"]),
    )

    # Signed-token validation, not unverified JWT text.
    claims_a = validate_access_token(resp_a.json()["access_token"])
    claims_b = validate_access_token(resp_b.json()["access_token"])

    assert claims_a["sub"] == str(seed["user_a"])
    assert claims_a["tenant_id"] == str(seed["tenant_a"])
    assert claims_a["role"] == "analyst"

    assert claims_b["sub"] == str(seed["user_b"])
    assert claims_b["tenant_id"] == str(seed["tenant_b"])
    assert claims_b["role"] == "lead"


@pytest.mark.asyncio
async def test_workspace_rejects_the_other_tenants_password(make_client, seed):
    client = make_client()

    a_pw_in_b = await client.post(
        "/api/v1/auth/login",
        json=_login_payload(seed["tenant_b_name"], seed["shared_email"], seed["password_a"]),
    )
    b_pw_in_a = await client.post(
        "/api/v1/auth/login",
        json=_login_payload(seed["tenant_a_name"], seed["shared_email"], seed["password_b"]),
    )

    for resp in (a_pw_in_b, b_pw_in_a):
        assert resp.status_code == 401
        assert resp.json() == {"detail": "Invalid credentials"}


# --------------------------------------------------------------------------
# 6-7. enumeration-resistant failures
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_all_failure_modes_answer_identically(make_client, seed):
    client = make_client()

    failures = [
        # unknown workspace (real email + real password)
        _login_payload(f"no-such-{uuid4().hex[:8]}", seed["shared_email"], seed["password_a"]),
        # unknown email within a real workspace
        _login_payload(
            seed["tenant_a_name"], f"nobody-{uuid4().hex[:8]}@example.com", seed["password_a"]
        ),
        # wrong password for a real account in its real workspace
        _login_payload(seed["tenant_a_name"], seed["shared_email"], "WrongPass123!"),
        # inactive account with its correct password
        _login_payload(
            seed["tenant_a_name"], seed["inactive_email"], seed["password_inactive"]
        ),
    ]

    bodies = []
    for payload in failures:
        resp = await client.post("/api/v1/auth/login", json=payload)
        bodies.append((resp.status_code, resp.json()))

    assert bodies == [(401, {"detail": "Invalid credentials"})] * len(failures)


@pytest.mark.asyncio
async def test_missing_workspace_field_cannot_trigger_global_lookup(make_client, seed):
    """The shared email + correct password must NOT authenticate without a
    workspace: no global email-only fallback exists."""
    client = make_client()

    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": seed["shared_email"], "password": seed["password_a"]},
    )
    assert resp.status_code == 422

    # ...and with a workspace the same credentials succeed (control).
    control = await client.post(
        "/api/v1/auth/login",
        json=_login_payload(seed["tenant_a_name"], seed["shared_email"], seed["password_a"]),
    )
    assert control.status_code == 200


# --------------------------------------------------------------------------
# 8. refresh cookie and refresh endpoint compatibility
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_refresh_cookie_and_refresh_preserve_tenant(make_client, seed):
    from app.core.config import get_settings
    from app.core.security import validate_access_token

    client = make_client()

    resp = await client.post(
        "/api/v1/auth/login",
        json=_login_payload(seed["tenant_a_name"], seed["shared_email"], seed["password_a"]),
    )
    assert resp.status_code == 200

    set_cookie = resp.headers.get("set-cookie", "")
    assert "soc_refresh_token=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    expected_max_age = int(get_settings().refresh_token_expire_days * 24 * 60 * 60)
    assert f"Max-Age={expected_max_age}" in set_cookie

    refresh = await client.post("/api/v1/auth/refresh")
    assert refresh.status_code == 200

    claims = validate_access_token(refresh.json()["access_token"])
    assert claims["sub"] == str(seed["user_a"])
    assert claims["tenant_id"] == str(seed["tenant_a"])
