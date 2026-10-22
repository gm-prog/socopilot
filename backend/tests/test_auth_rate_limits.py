"""Auth rate limits are genuinely enforced on the routed endpoints.

The limits are exercised through real HTTP calls against the ASGI app, so a
decorator that is present but ineffective (wrong signature, unwired exception
handler, per-request key that can be spoofed) fails these tests.

Determinism: the limiter's own clock is never waited on except in the single
explicit window-expiry case. Every other test makes exhaustion cheap by
overriding `rate_limit._auth_limit`, and the shared in-memory limiter is reset
around each case so no state leaks between them.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.core import rate_limit
from app.core.config import get_settings
from app.core.dependencies import get_db
from app.core.rate_limit import limiter
from app.main import app

LOGIN_URL = "/api/v1/auth/login"
REFRESH_URL = "/api/v1/auth/refresh"
REGISTER_URL = "/api/v1/auth/register"

LOGIN_BODY = {
    "tenant_name": "rate-limit-tenant",
    "email": "nobody@example.com",
    "password": "Password123!",
}


class FakeResult:
    def __init__(self, obj):
        self._obj = obj

    def scalar_one_or_none(self):
        return self._obj


class EmptySession(SimpleNamespace):
    """Resolves no tenant and no user, so auth attempts reach the 401 path."""

    def __init__(self):
        super().__init__()
        self.tenant = None
        self.users: list = []
        self.execute = AsyncMock(side_effect=self._execute)
        self.flush = AsyncMock()
        self.commit = AsyncMock()
        self.rollback = AsyncMock()

    def add(self, obj):
        if hasattr(obj, "hashed_password"):
            self.users.append(obj)

    async def _execute(self, statement):
        return FakeResult(None)


@pytest.fixture(autouse=True)
def reset_limiter():
    """Test isolation: the limiter is process-local, so clear it every case."""
    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture(autouse=True)
def cheap_exhaustion(monkeypatch):
    """Two requests per window instead of ten, so no test needs a real wait."""
    monkeypatch.setattr(rate_limit, "_auth_limit", lambda default: "2/minute")


@pytest.fixture
async def client():
    session = EmptySession()

    async def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as c:
            c.session = session
            yield c
    finally:
        app.dependency_overrides.pop(get_db, None)


async def _codes(client, url, *, count=3, method="post", **kwargs):
    results = []
    for _ in range(count):
        resp = await getattr(client, method)(url, **kwargs)
        results.append(resp)
    return results


# ---------------------------------------------------------------------------
# The limits are actually invoked on the routed endpoints
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_login_limit_is_enforced(client):
    responses = await _codes(client, LOGIN_URL, json=LOGIN_BODY)

    assert [r.status_code for r in responses[:2]] == [401, 401]
    assert responses[2].status_code == 429
    # A throttled request must never turn into a successful authentication.
    assert "access_token" not in responses[2].json()


@pytest.mark.asyncio
async def test_refresh_limit_is_enforced(client):
    responses = await _codes(client, REFRESH_URL)

    assert [r.status_code for r in responses[:2]] == [401, 401]
    assert responses[2].status_code == 429
    assert "access_token" not in responses[2].json()


@pytest.mark.asyncio
async def test_registration_remains_limited(client):
    responses = []
    for index in range(3):
        responses.append(
            await client.post(
                REGISTER_URL,
                json={
                    "email": f"user{index}@example.com",
                    "password": "Password123!",
                    "tenant_name": f"tenant-{index}",
                },
            )
        )

    assert [r.status_code for r in responses[:2]] == [201, 201]
    assert responses[2].status_code == 429
    assert "access_token" not in responses[2].json()


@pytest.mark.asyncio
async def test_requests_under_the_limit_are_handled_normally(client):
    resp = await client.post(LOGIN_URL, json=LOGIN_BODY)

    # Reaches the endpoint and fails authentication, rather than being throttled.
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid credentials"


# ---------------------------------------------------------------------------
# Counter / reset semantics
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_limiter_reset_clears_the_counter(client):
    await _codes(client, LOGIN_URL, json=LOGIN_BODY, count=2)

    limiter.reset()

    resp = await client.post(LOGIN_URL, json=LOGIN_BODY)
    assert resp.status_code == 401, "counter was not cleared by reset()"


@pytest.mark.asyncio
async def test_window_expiry_restores_capacity(client, monkeypatch):
    """A one-second window really does roll over (the only real wait here)."""
    monkeypatch.setattr(rate_limit, "_auth_limit", lambda default: "1/second")

    first = await client.post(LOGIN_URL, json=LOGIN_BODY)
    second = await client.post(LOGIN_URL, json=LOGIN_BODY)
    assert first.status_code == 401
    assert second.status_code == 429

    await asyncio.sleep(1.2)

    recovered = await client.post(LOGIN_URL, json=LOGIN_BODY)
    assert recovered.status_code == 401


# ---------------------------------------------------------------------------
# Client-identity trust
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_spoofed_forwarded_header_cannot_fragment_identity(client):
    """Rotating X-Forwarded-For must not mint a fresh bucket per request."""
    codes = []
    for spoofed in ("1.2.3.4", "5.6.7.8", "9.9.9.9"):
        resp = await client.post(
            LOGIN_URL, json=LOGIN_BODY, headers={"X-Forwarded-For": spoofed}
        )
        codes.append(resp.status_code)

    # One shared bucket: the third distinct "client" is still throttled.
    assert codes == [401, 401, 429]


@pytest.mark.asyncio
async def test_forwarded_header_is_used_when_peer_is_a_trusted_proxy(
    client, monkeypatch
):
    """Behind a configured proxy, distinct clients do get distinct buckets."""
    monkeypatch.setattr(rate_limit, "is_trusted_proxy", lambda host: True)

    codes = []
    for forwarded in ("1.2.3.4", "5.6.7.8", "9.9.9.9"):
        resp = await client.post(
            LOGIN_URL, json=LOGIN_BODY, headers={"X-Forwarded-For": forwarded}
        )
        codes.append(resp.status_code)

    assert codes == [401, 401, 401]


# ---------------------------------------------------------------------------
# get_client_key / is_trusted_proxy unit coverage
# ---------------------------------------------------------------------------


def _stub_request(client_host, headers=None):
    return SimpleNamespace(
        client=SimpleNamespace(host=client_host),
        headers={k.lower(): v for k, v in (headers or {}).items()},
    )


def test_client_key_ignores_forwarded_headers_when_no_proxy_is_trusted(monkeypatch):
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "")

    request = _stub_request("10.0.0.5", {"X-Forwarded-For": "1.2.3.4"})
    assert rate_limit.get_client_key(request) == "10.0.0.5"


def test_client_key_honours_forwarded_headers_from_a_trusted_proxy(monkeypatch):
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "10.0.0.0/8")

    request = _stub_request("10.0.0.5", {"X-Forwarded-For": "1.2.3.4, 10.0.0.5"})
    assert rate_limit.get_client_key(request) == "1.2.3.4"


def test_client_key_falls_back_to_x_real_ip_then_direct_peer(monkeypatch):
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "10.0.0.9")

    assert rate_limit.get_client_key(
        _stub_request("10.0.0.9", {"X-Real-IP": "8.8.8.8"})
    ) == "8.8.8.8"
    assert rate_limit.get_client_key(_stub_request("10.0.0.9")) == "10.0.0.9"


def test_trusted_proxy_matching_supports_cidr_and_exact_addresses(monkeypatch):
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "10.0.0.0/8, 192.168.1.7")

    assert rate_limit.is_trusted_proxy("10.9.9.9") is True
    assert rate_limit.is_trusted_proxy("192.168.1.7") is True
    assert rate_limit.is_trusted_proxy("192.168.1.8") is False
    assert rate_limit.is_trusted_proxy("203.0.113.1") is False
    assert rate_limit.is_trusted_proxy(None) is False


def test_trusting_nothing_is_the_default(monkeypatch):
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "")

    assert rate_limit.is_trusted_proxy("10.0.0.5") is False
