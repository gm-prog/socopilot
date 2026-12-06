from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.dependencies import get_db
from app.core.security import get_password_hash
from app.main import app


class FakeResult:
    def __init__(self, obj):
        self._obj = obj

    def scalar_one_or_none(self):
        return self._obj


class FakeSession(SimpleNamespace):
    def __init__(self, user):
        super().__init__()
        self.user = user
        self.execute = AsyncMock(side_effect=self._execute)
        self.add = lambda _obj: None
        self.flush = AsyncMock()
        self.rollback = AsyncMock()
        self.commit = AsyncMock()

    async def _execute(self, statement):
        sql = str(statement)
        if "FROM tenants" in sql:
            return FakeResult(None)
        if "FROM users JOIN tenants" in sql and "tenants.name" in sql and "users.email" in sql:
            return FakeResult(self.user)
        if "FROM users" in sql and "WHERE users.id" in sql:
            return FakeResult(self.user)
        return FakeResult(None)


def make_user():
    return SimpleNamespace(
        id=uuid4(),
        tenant_id=uuid4(),
        email="smoke-test@example.com",
        hashed_password=get_password_hash("Password123!"),
        role="admin",
        is_active=True,
    )


@pytest.mark.asyncio
async def test_auth_register_login_refresh():
    user = make_user()
    fake_session = FakeSession(user)

    async def override_get_db():
        yield fake_session

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        register_resp = await client.post(
            "/api/v1/auth/register",
            json={
                "email": user.email,
                "password": "Password123!",
                "tenant_name": "smoke-test-tenant",
                # Public self-service registration may only ever produce the
                # least-privileged role. Sending "admin" here used to be
                # accepted and persisted, which is the escalation this suite now
                # guards against.
                "role": "analyst",
            },
        )
        assert register_resp.status_code == 201
        assert register_resp.json().get("access_token")

        login_resp = await client.post(
            "/api/v1/auth/login",
            json={
                "tenant_name": "smoke-test-tenant",
                "email": user.email,
                "password": "Password123!",
            },
        )
        assert login_resp.status_code == 200
        assert login_resp.json().get("access_token")
        assert "soc_refresh_token" in login_resp.cookies

        refresh_resp = await client.post("/api/v1/auth/refresh")
        assert refresh_resp.status_code == 200
        assert refresh_resp.json().get("access_token")

    app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_login_validation_and_generic_failures(monkeypatch):
    import app.api.v1.auth as auth
    user = make_user()
    session = FakeSession(user)
    async def override():
        yield session
    app.dependency_overrides[get_db] = override
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            missing = await client.post('/api/v1/auth/login', json={"email": user.email, "password": "Password123!"})
            assert missing.status_code == 422
            session.execute.assert_not_called()
            for name in ("a", "a" * 256):
                resp = await client.post('/api/v1/auth/login', json={"tenant_name": name, "email": user.email, "password": "Password123!"})
                assert resp.status_code == 422
            monkeypatch.setattr(auth, 'get_password_hash', lambda _: pytest.fail('request generated a hash'))
            from app.core.security import pwd_context
            monkeypatch.setattr(pwd_context, 'hash', lambda *a, **kw: pytest.fail('request generated a hash'))
            real_verify = auth.verify_password
            from unittest.mock import Mock
            verifier = Mock(wraps=real_verify)
            monkeypatch.setattr(auth, 'verify_password', verifier)
            for mode in ('unknown-workspace', 'unknown-email', 'wrong-password', 'inactive'):
                session.user = None if mode.startswith('unknown') else user
                user.is_active = mode != 'inactive'
                response = await client.post('/api/v1/auth/login', json={"tenant_name": "workspace", "email": user.email, "password": "WrongPassword" if mode == 'wrong-password' else "Password123!"})
                assert response.status_code == 401
                assert response.json() == {"detail": "Invalid credentials"}
            assert verifier.call_count == 4
            statement = str(session.execute.call_args.args[0])
            assert 'JOIN tenants' in statement and 'tenants.name' in statement and 'users.email' in statement
    finally:
        app.dependency_overrides.pop(get_db, None)
