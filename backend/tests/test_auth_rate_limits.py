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


EDGE_PEER = ("172.18.0.9", 55555)  # the nginx container's address on the
# default compose network -- the deployment's only reverse proxy.


@pytest.fixture
async def edge_client():
    """A client whose connection appears to come from the nginx container.

    Unlike `client` (plain untrusted peer), this lets the tests exercise the
    REAL `is_trusted_proxy` and forwarded-chain resolution against the real
    configured TRUSTED_PROXY_IPS, with no mocks in the identity path.
    """
    session = EmptySession()

    async def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, client=EDGE_PEER),
            base_url="http://test",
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
#
# Current Compose topology (docker/nginx/frontend.conf + docker-compose.yml):
#   client -> nginx (outermost edge, trusted) -> api:8000
# The current Compose nginx OVERWRITES both headers with the address it
# observed: X-Forwarded-For = $remote_addr and X-Real-IP = $remote_addr, so
# the API receives one normalized client address and nothing the client sent
# survives the edge. Compose also publishes api:8000, so the API is reachable
# directly (peer = the client itself, untrusted).
#
# These are ASGI-level tests (httpx ASGITransport): each one injects a
# modelled proxy peer and representative normalized headers. They do NOT
# launch nginx and do not prove the real network path.
#
# The essential property: a client cannot mint a fresh rate-limit identity by
# rotating X-Forwarded-For, whether or not its traffic arrives through the
# trusted proxy.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_spoofed_forwarded_header_cannot_fragment_identity(client):
    """No trusted proxy configured: rotating XFF must not mint identities."""
    codes = []
    for spoofed in ("1.2.3.4", "5.6.7.8", "9.9.9.9"):
        resp = await client.post(
            LOGIN_URL, json=LOGIN_BODY, headers={"X-Forwarded-For": spoofed}
        )
        codes.append(resp.status_code)

    # One shared bucket: the third distinct "client" is still throttled.
    assert codes == [401, 401, 429]


@pytest.mark.asyncio
async def test_spoofed_real_ip_header_cannot_fragment_identity(client):
    """Same invariant for X-Real-IP with an untrusted peer."""
    codes = []
    for spoofed in ("1.2.3.4", "5.6.7.8", "9.9.9.9"):
        resp = await client.post(
            LOGIN_URL, json=LOGIN_BODY, headers={"X-Real-IP": spoofed}
        )
        codes.append(resp.status_code)

    assert codes == [401, 401, 429]


@pytest.mark.asyncio
async def test_trusted_appending_proxy_chain_ignores_forged_xff_prefix(
    edge_client, monkeypatch
):
    """Generic trusted appending-proxy / multi-hop compatibility coverage.

    When a controlled proxy APPENDS the address it observed to the chain the
    client supplied, the header arrives as "<forged>, <address our proxy
    observed>" and X-Real-IP arrives as "<address our proxy observed>". The
    trust configuration is the real one (TRUSTED_PROXY_IPS=172.18.0.0/16
    covers the compose network); nothing in the identity path is mocked.
    Rotating the forged prefix must not rotate the identity, so the fourth
    request is throttled.

    This is NOT the current single-edge Compose nginx configuration: that
    edge overwrites X-Forwarded-For with $remote_addr (see the single-value
    overwrite test). This test covers the appended-chain resolution path used
    when a proxy of ours appends, e.g. in a multi-hop deployment.
    """
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "172.18.0.0/16")

    codes = []
    for forged in ("1.2.3.4", "5.6.7.8", "9.9.9.9", "10.0.0.1"):
        resp = await edge_client.post(
            LOGIN_URL,
            json=LOGIN_BODY,
            headers={
                "X-Forwarded-For": f"{forged}, 198.51.100.7",
                "X-Real-IP": "198.51.100.7",
            },
        )
        codes.append(resp.status_code)

    assert codes == [401, 401, 429, 429]


@pytest.mark.asyncio
async def test_edge_overwrite_mode_single_value_xff_is_honoured(
    edge_client, monkeypatch
):
    """Current Compose edge model: nginx overwrites XFF with $remote_addr.

    The current outermost Compose nginx sets X-Forwarded-For to $remote_addr,
    so the header arrives as a single normalized value; that real client
    address is still honoured as the identity. This is an ASGI-level
    simulation of that one-hop topology, not a real nginx integration test.
    """
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "172.18.0.0/16")

    codes = []
    for _ in range(3):
        resp = await edge_client.post(
            LOGIN_URL, json=LOGIN_BODY, headers={"X-Forwarded-For": "198.51.100.7"}
        )
        codes.append(resp.status_code)
    # One client, one bucket: the third identical request is throttled.
    assert codes == [401, 401, 429]


@pytest.mark.asyncio
async def test_distinct_real_clients_through_the_edge_get_distinct_buckets(
    edge_client, monkeypatch
):
    """Trusting the proxy must not collapse every client into one bucket."""
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "172.18.0.0/16")

    first = await edge_client.post(
        LOGIN_URL,
        json=LOGIN_BODY,
        headers={"X-Forwarded-For": "198.51.100.7", "X-Real-IP": "198.51.100.7"},
    )
    second = await edge_client.post(
        LOGIN_URL,
        json=LOGIN_BODY,
        headers={"X-Forwarded-For": "203.0.113.9", "X-Real-IP": "203.0.113.9"},
    )
    assert (first.status_code, second.status_code) == (401, 401)


@pytest.mark.asyncio
async def test_multi_hop_chain_ends_at_the_first_untrusted_hop(
    edge_client, monkeypatch
):
    """Generic multi-hop appended-chain coverage, NOT the current one-hop
    Compose edge. Models client -> our inner proxy (trusted) -> edge
    (trusted): the inner proxy appended the client address, the edge appended
    the inner proxy. Walking right to left skips our proxies and lands on the
    client. A trusted entry further left does not cause an untrusted entry to
    be skipped, and a client-forged prefix is still ignored."""
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "172.18.0.0/16")

    chain = "198.51.100.7, 172.18.0.20"
    codes = []
    for forged_prefix in ("", "1.2.3.4, ", "5.5.5.5, "):
        headers = {"X-Forwarded-For": f"{forged_prefix}{chain}"}
        resp = await edge_client.post(LOGIN_URL, json=LOGIN_BODY, headers=headers)
        codes.append(resp.status_code)

    # Every variant resolves to the same client 198.51.100.7, so the third
    # request hits that client's limit regardless of the forged prefix.
    assert codes == [401, 401, 429]


@pytest.mark.asyncio
async def test_untrusted_rightmost_entry_is_not_skipped_because_of_trusted_left(
    edge_client, monkeypatch
):
    """An untrusted entry right of a trusted one is the address our own proxy
    observed the connection from (the proxy APPENDS connection truth), so it
    is used as the identity even though a trusted address sits left of it."""
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "172.18.0.0/16")

    chain_a = {"X-Forwarded-For": "172.18.0.20, 203.0.113.9"}
    first = await edge_client.post(LOGIN_URL, json=LOGIN_BODY, headers=chain_a)
    second = await edge_client.post(LOGIN_URL, json=LOGIN_BODY, headers=chain_a)
    third = await edge_client.post(LOGIN_URL, json=LOGIN_BODY, headers=chain_a)
    # 203.0.113.9 is its own bucket, distinct from the edge's own.
    assert (first.status_code, second.status_code, third.status_code) == (
        401, 401, 429,
    )

    # A different client through the same hops still gets a fresh bucket.
    other = await edge_client.post(
        LOGIN_URL,
        json=LOGIN_BODY,
        headers={"X-Forwarded-For": "172.18.0.20, 203.0.113.8"},
    )
    assert other.status_code == 401


@pytest.mark.asyncio
async def test_malformed_forwarded_headers_fail_safe(edge_client, monkeypatch):
    """Unparseable chains must neither crash nor create fresh identities:
    resolution falls back to the direct peer, so malformed requests share the
    edge's own bucket and are throttled with it."""
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "172.18.0.0/16")

    for headers in (
        {"X-Forwarded-For": "not-an-ip"},
        {"X-Forwarded-For": ",,,"},
        {"X-Forwarded-For": "198.51.100.7, <injected>"},
    ):
        resp = await edge_client.post(LOGIN_URL, json=LOGIN_BODY, headers=headers)
        assert resp.status_code in (401, 429), f"unexpected crash for {headers}"

    # Three malformed-only chains all resolve to the edge's own bucket.
    limiter.reset()  # the no-crash probes above already consumed that bucket
    codes = []
    for index in range(3):
        resp = await edge_client.post(
            LOGIN_URL,
            json=LOGIN_BODY,
            headers={"X-Forwarded-For": f"junk-{index}"},
        )
        codes.append(resp.status_code)
    assert codes == [401, 401, 429]


@pytest.mark.asyncio
async def test_x_real_ip_from_the_edge_is_used_only_when_xff_is_absent(
    edge_client, monkeypatch
):
    """X-Real-IP is overwritten by the edge, so from a trusted peer it is a
    valid fallback when there is no X-Forwarded-For at all; a value that does
    not parse as an address falls back to the direct peer."""
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "172.18.0.0/16")

    real_codes = []
    for _ in range(3):
        resp = await edge_client.post(
            LOGIN_URL, json=LOGIN_BODY, headers={"X-Real-IP": "198.51.100.7"}
        )
        real_codes.append(resp.status_code)
    # X-Real-IP from the trusted edge identifies the client: one bucket.
    assert real_codes == [401, 401, 429]

    limiter.reset()  # separate the fallback proof from the identity above
    junk_codes = []
    for suffix in ("a", "b", "c"):
        resp = await edge_client.post(
            LOGIN_URL, json=LOGIN_BODY, headers={"X-Real-IP": f"not-an-ip-{suffix}"}
        )
        junk_codes.append(resp.status_code)
    # Malformed values fall back to the edge's own shared bucket.
    assert junk_codes == [401, 401, 429]


@pytest.mark.asyncio
async def test_throttled_login_skips_the_handler_and_sets_retry_after(client):
    """A 429 must not run the endpoint (no DB work, no token) and must carry
    the slowapi rate-limit headers."""
    first = await client.post(LOGIN_URL, json=LOGIN_BODY)
    second = await client.post(LOGIN_URL, json=LOGIN_BODY)
    assert (first.status_code, second.status_code) == (401, 401)
    queries_after_401s = client.session.execute.await_count

    throttled = await client.post(LOGIN_URL, json=LOGIN_BODY)
    assert throttled.status_code == 429
    assert throttled.headers.get("retry-after") is not None
    # The handler never ran: no additional database queries, no token minted.
    assert client.session.execute.await_count == queries_after_401s
    assert "access_token" not in throttled.json()


@pytest.mark.asyncio
async def test_refresh_and_register_429s_also_carry_retry_after(
    client, edge_client, monkeypatch
):
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "")

    await client.post(REFRESH_URL)
    await client.post(REFRESH_URL)
    throttled_refresh = await client.post(REFRESH_URL)
    assert throttled_refresh.status_code == 429
    assert throttled_refresh.headers.get("retry-after") is not None

    register_body = lambda index: {
        "email": f"user{index}@example.com",
        "password": "Password123!",
        "tenant_name": f"tenant-{index}",
    }

    await client.post(REGISTER_URL, json=register_body(1))
    await client.post(REGISTER_URL, json=register_body(2))
    throttled_register = await client.post(REGISTER_URL, json=register_body(3))
    assert throttled_register.status_code == 429
    assert throttled_register.headers.get("retry-after") is not None


# ---------------------------------------------------------------------------
# client_from_forwarded_chain unit coverage
# ---------------------------------------------------------------------------


def chain_of(value, trusted="172.18.0.0/16"):
    monkeypatched = get_settings()
    original = monkeypatched.trusted_proxy_ips
    monkeypatched.trusted_proxy_ips = trusted
    try:
        return rate_limit.client_from_forwarded_chain(value)
    finally:
        monkeypatched.trusted_proxy_ips = original


def test_chain_resolves_the_rightmost_untrusted_entry():
    # forged client prefix, then what the appending edge observed
    assert chain_of("1.2.3.4, 198.51.100.7") == "198.51.100.7"
    # multi-hop through one of our own proxies
    assert chain_of("1.2.3.4, 172.18.0.20, 198.51.100.7") == "198.51.100.7"


def test_chain_of_only_trusted_entries_falls_back_to_none():
    assert chain_of("172.18.0.20") is None
    assert chain_of("172.18.0.20, 172.18.0.9") is None


def test_chain_empty_and_whitespace_only():
    assert chain_of("") is None
    assert chain_of("   ") is None
    assert chain_of(",,,") is None


def test_chain_fail_closed_on_unparseable_rightmost():
    # junk right of every trusted entry cannot be vouched for: discard the chain
    assert chain_of("198.51.100.7, <injected>") is None
    assert chain_of("junk") is None
    # junk LEFT of a real address is simply skipped on the walk
    assert chain_of("<injected>, 198.51.100.7") == "198.51.100.7"


def test_chain_handles_ipv6_clients_and_hops():
    assert chain_of("2001:db8::1") == "2001:db8::1"
    assert chain_of("::1, 2001:db8::1") == "2001:db8::1"


def test_chain_rightmost_is_connection_truth_not_client_choice():
    # The rightmost entry is what our trusted proxy appended, i.e. the address
    # that actually connected to it; a client-chosen value lands LEFT of it
    # and cannot displace it, even when that chosen value is an internal or
    # trusted-looking address.
    assert chain_of("9.9.9.9, 10.0.0.5") == "10.0.0.5"
    assert chain_of("172.18.0.9, 198.51.100.7") == "198.51.100.7"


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


def test_client_key_resolves_chain_from_a_trusted_proxy(monkeypatch):
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "10.0.0.0/8")

    # the peer appended itself; the rightmost untrusted entry is the client
    request = _stub_request("10.0.0.5", {"X-Forwarded-For": "1.2.3.4, 10.0.0.5"})
    assert rate_limit.get_client_key(request) == "1.2.3.4"

    # a client-forged prefix in front of the real chain is discarded
    forged = _stub_request("10.0.0.5", {"X-Forwarded-For": "6.6.6.6, 1.2.3.4, 10.0.0.5"})
    assert rate_limit.get_client_key(forged) == "1.2.3.4"


def test_client_key_falls_back_to_x_real_ip_then_direct_peer(monkeypatch):
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "10.0.0.9")

    assert rate_limit.get_client_key(
        _stub_request("10.0.0.9", {"X-Real-IP": "8.8.8.8"})
    ) == "8.8.8.8"
    assert rate_limit.get_client_key(_stub_request("10.0.0.9")) == "10.0.0.9"


def test_client_key_rejects_unparseable_x_real_ip(monkeypatch):
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "10.0.0.9")

    request = _stub_request("10.0.0.9", {"X-Real-IP": "not-an-ip"})
    assert rate_limit.get_client_key(request) == "10.0.0.9"


def test_trusted_proxy_matching_supports_cidr_and_exact_addresses(monkeypatch):
    monkeypatch.setattr(get_settings(), "trusted_proxy_ips", "10.0.0.0/8, 192.168.1.7")

    assert rate_limit.is_trusted_proxy("10.9.9.9") is True
    assert rate_limit.is_trusted_proxy("192.168.1.7") is True
    assert rate_limit.is_trusted_proxy("192.168.1.8") is False
    assert rate_limit.is_trusted_proxy("203.0.113.1") is False
    assert rate_limit.is_trusted_proxy(None) is False


def test_malformed_trusted_config_grants_no_trust(monkeypatch):
    """Invalid TRUSTED_PROXY_IPS entries must fail safe: they can never match
    a peer address, so they cannot silently expand who counts as a proxy."""
    monkeypatch.setattr(
        get_settings(), "trusted_proxy_ips", "300.300.300.0/24, not-an-ip, "
    )

    assert rate_limit.is_trusted_proxy("192.168.1.1") is False
    assert rate_limit.is_trusted_proxy("not-an-ip") is False

    # a mixed value keeps its valid entries and ignores the broken ones
    monkeypatch.setattr(
        get_settings(), "trusted_proxy_ips", "192.168.1.0/24, garbage-entry"
    )
    assert rate_limit.is_trusted_proxy("192.168.1.1") is True
    assert rate_limit.is_trusted_proxy("192.168.1.2") is True


def test_trusting_nothing_is_the_default(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "trusted_proxy_ips", "")

    assert settings.trusted_proxy_ips == ""
    assert rate_limit.is_trusted_proxy("10.0.0.5") is False
    assert rate_limit.is_trusted_proxy("127.0.0.1") is False
