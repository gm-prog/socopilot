"""Root /ws/alerts handshake: subprotocol auth, no URL token, Origin allowlist.

Same standalone style as test_ws_leak.py: the endpoint module is driven with
fake sockets, no real JWT, no Redis, no running server.
"""

import asyncio
import sys
from pathlib import Path
from unittest.mock import MagicMock

backend = Path(__file__).resolve().parents[1]
if str(backend) not in sys.path:
    sys.path.insert(0, str(backend))

from app.api.ws import alerts as ws_under_test  # noqa: E402

VALID_TOKEN = "good.jwt.token"


class FakeApp:
    def __init__(self, manager):
        self.state = MagicMock()
        self.state.alerts_ws_manager = manager


class FakeManager:
    """Records registrations with the same API as AlertsWebSocketManager.

    `registered` is an append-only log: the endpoint's cleanup calls
    disconnect(), but for these handshake tests we assert on what was
    registered, not on liveness after cleanup.
    """

    def __init__(self):
        self.registered = []

    async def connect(self, tenant_id, websocket, *, accepted=False):
        self.registered.append((tenant_id, websocket, accepted))

    async def disconnect(self, tenant_id, websocket):
        return None


class FakeWebSocket:
    def __init__(self, token=VALID_TOKEN, origin=None, query=""):
        self.accepted = False
        self.closed_with = None
        headers = {}
        if token:
            headers["sec-websocket-protocol"] = ", ".join(["access_token", token])
        if origin is not None:
            headers["origin"] = origin
        self.headers = headers
        self.query_params = dict(pair.split("=", 1) for pair in query.split("&") if pair)
        self.app = FakeApp(FakeManager())

    async def accept(self, subprotocol=None):
        self.accepted = True
        # Mirror the real Starlette API so negotiation assertions stay
        # possible if this suite grows; the endpoint may select the
        # non-secret "access_token" marker only.
        self.accepted_subprotocol = subprotocol

    async def close(self, code=1000, reason=None):
        self.closed_with = (code, reason)

    async def receive_text(self):
        raise RuntimeError("client vanished")


def run(coro):
    return asyncio.run(coro)


def stub_validation(monkeypatch, payload=None):
    def _validate(token):
        if token != VALID_TOKEN:
            raise ws_under_test.TokenValidationError("invalid_token")
        return payload or {"sub": "user-1", "tenant_id": "tenant-1"}

    monkeypatch.setattr(ws_under_test, "validate_access_token", _validate)


def registered_manager(socket):
    return socket.app.state.alerts_ws_manager


def test_subprotocol_token_registers_under_verified_tenant(monkeypatch):
    stub_validation(monkeypatch)
    socket = FakeWebSocket()
    run(ws_under_test.alerts_socket(socket))
    assert socket.closed_with is None
    assert registered_manager(socket).registered == [("tenant-1", socket, True)]


def test_token_in_query_string_is_ignored(monkeypatch):
    """The query string is logged by proxies; it must never authenticate."""
    stub_validation(monkeypatch)
    socket = FakeWebSocket(token=None, query="token=good.jwt.token")
    run(ws_under_test.alerts_socket(socket))
    assert socket.closed_with == (1008, "Unauthorized")
    assert registered_manager(socket).registered == []


def test_invalid_token_closes_1008(monkeypatch):
    stub_validation(monkeypatch)
    socket = FakeWebSocket(token="forged.jwt.token")
    run(ws_under_test.alerts_socket(socket))
    assert socket.closed_with == (1008, "Unauthorized")


def test_authorization_header_is_accepted_for_non_browser_clients(monkeypatch):
    stub_validation(monkeypatch)
    socket = FakeWebSocket(token=None)
    socket.headers["authorization"] = f"Bearer {VALID_TOKEN}"
    run(ws_under_test.alerts_socket(socket))
    assert socket.closed_with is None
    assert registered_manager(socket).registered == [("tenant-1", socket, True)]


def test_disallowed_origin_is_closed_1008(monkeypatch):
    stub_validation(monkeypatch)
    socket = FakeWebSocket(origin="https://evil.example")
    run(ws_under_test.alerts_socket(socket))
    assert socket.closed_with == (1008, "Origin not allowed")
    assert registered_manager(socket).registered == []


def test_allowed_origin_passes(monkeypatch):
    stub_validation(monkeypatch)
    socket = FakeWebSocket(origin="http://localhost:5173")
    run(ws_under_test.alerts_socket(socket))
    assert socket.closed_with is None
    assert registered_manager(socket).registered == [("tenant-1", socket, True)]


def test_missing_tenant_claim_closes_1008(monkeypatch):
    stub_validation(monkeypatch, payload={"sub": "user-1"})
    socket = FakeWebSocket()
    run(ws_under_test.alerts_socket(socket))
    assert socket.closed_with == (1008, "Unauthorized")
    assert registered_manager(socket).registered == []


def test_socket_never_accepted_payload_before_auth():
    """Auth happens before any tenant-scoped send: there is no send path at
    all pre-auth, and the handshake closes with the policy code on failure."""
    socket = FakeWebSocket(token=None)
    run(ws_under_test.alerts_socket(socket))
    assert socket.accepted  # accepted so the browser can observe 1008
    assert socket.closed_with == (1008, "Unauthorized")
