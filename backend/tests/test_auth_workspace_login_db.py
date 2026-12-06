"""Real PostgreSQL login tests; only a unique, isolated schema is dropped."""
import os
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from app.core.dependencies import get_db
from app.core.security import decode_access_token, get_password_hash
from app.db.models.tenant import Tenant
from app.db.models.user import User
from app.main import app

pytestmark = pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="requires disposable TEST_DATABASE_URL")


@pytest.fixture
async def db_case():
    sync_url = os.environ["TEST_DATABASE_URL"]
    async_url = os.environ.get("TEST_DATABASE_URL_ASYNC") or sync_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://").replace("postgresql://", "postgresql+asyncpg://")
    sync_target, async_target = make_url(sync_url), make_url(async_url)
    if (sync_target.host, sync_target.port or 5432, sync_target.database, sync_target.username) != (async_target.host, async_target.port or 5432, async_target.database, async_target.username):
        raise RuntimeError("sync and async test URLs must target the same disposable database")
    schema = "p1_" + uuid4().hex
    admin = create_engine(sync_url)
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    sync = create_engine(sync_url, connect_args={"options": f"-csearch_path={schema}"})
    async_engine = create_async_engine(async_url, connect_args={"server_settings": {"search_path": schema}})
    try:
        Tenant.__table__.create(sync)
        User.__table__.create(sync)
        with Session(sync, expire_on_commit=False) as session:
            a, b = Tenant(name=" Case Workspace "), Tenant(name="Second Workspace")
            session.add_all([a, b])
            session.flush()
            ua = User(tenant_id=a.id, email="same@example.com", hashed_password=get_password_hash("password-a"), role="admin", is_active=True)
            ub = User(tenant_id=b.id, email="same@example.com", hashed_password=get_password_hash("password-b"), role="analyst", is_active=True)
            inactive = User(tenant_id=a.id, email="inactive@example.com", hashed_password=get_password_hash("password-a"), role="analyst", is_active=False)
            session.add_all([ua, ub, inactive])
            session.commit()
            expected = [(a.name, str(a.id), str(ua.id), ua.role), (b.name, str(b.id), str(ub.id), ub.role)]
        sessions = async_sessionmaker(async_engine, expire_on_commit=False)
        async def override():
            async with sessions() as session:
                yield session
        app.dependency_overrides[get_db] = override
        queries = []
        def track(_conn, _cursor, statement, _params, _context, _many):
            queries.append(statement)
        event.listen(async_engine.sync_engine, "before_cursor_execute", track)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, expected, queries
    finally:
        app.dependency_overrides.pop(get_db, None)
        await async_engine.dispose()
        sync.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin.dispose()


@pytest.mark.asyncio
async def test_two_workspaces_claims_and_refresh(db_case):
    client, rows, _ = db_case
    for (name, tenant, user, role), password in zip(rows, ["password-a", "password-b"]):
        response = await client.post('/api/v1/auth/login', json={"tenant_name": name, "email": "same@example.com", "password": password, "tenant_id": str(uuid4())})
        assert response.status_code == 200
        claims = decode_access_token(response.json()["access_token"])
        assert (claims["tenant_id"], claims["sub"], claims["role"]) == (tenant, user, role)
        cookie = response.headers["set-cookie"].lower()
        assert all(value in cookie for value in ("soc_refresh_token=", "httponly", "samesite=lax", "max-age=", "path=/"))
        refreshed = await client.post('/api/v1/auth/refresh')
        assert refreshed.status_code == 200
        claims = decode_access_token(refreshed.json()["access_token"])
        assert (claims["tenant_id"], claims["sub"], claims["role"]) == (tenant, user, role)


@pytest.mark.asyncio
async def test_generic_failures_and_missing_workspace_no_query(db_case):
    client, rows, queries = db_case
    cases = [(rows[0][0], "same@example.com", "password-b"), (rows[1][0], "same@example.com", "password-a"), ("absent workspace", "same@example.com", "password-a"), (rows[0][0], "absent@example.com", "password-a"), (rows[0][0], "inactive@example.com", "password-a"), (rows[0][0].strip(), "same@example.com", "password-a")]
    for name, email, password in cases:
        response = await client.post('/api/v1/auth/login', json={"tenant_name": name, "email": email, "password": password})
        assert response.status_code == 401 and response.json() == {"detail": "Invalid credentials"}
    queries.clear()
    response = await client.post('/api/v1/auth/login', json={"email": "same@example.com", "password": "password-a"})
    assert response.status_code == 422
    assert not queries
