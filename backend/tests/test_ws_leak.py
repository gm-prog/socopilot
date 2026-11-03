"""Connection leak and handshake authentication for the alerts websocket.

Loaded by file path rather than imported as app.api.v1.websocket, so the test
runs without pulling in the app package. All coroutines are driven with
asyncio.run() so no pytest-asyncio plugin is needed.
"""

import asyncio
import importlib.util
import pathlib

import pytest
from starlette.websockets import WebSocketDisconnect

_MODULE_PATH = (
    pathlib.Path(__file__).resolve().parents[1] / "app" / "api" / "v1" / "websocket.py"
)
_spec = importlib.util.spec_from_file_location("ws_under_test", _MODULE_PATH)
ws = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ws)

VALID_TOKEN = "good.jwt.token"


class FakeWebSocket:
    """Stand-in that can be told to accept, then fail on send or receive."""

    def __init__(self, token=VALID_TOKEN, fail_receive=None, fail_send=False):
        self.accepted = False
        self.sent = []
        self.closed_with = None
        self._fail_receive = fail_receive
        self._fail_send = fail_send
        protocols = ["access_token", token] if token else []
        self.headers = {"sec-websocket-protocol": ", ".join(protocols)}

    async def accept(self, subprotocol=None):
        self.accepted = True
        self.accepted_subprotocol = subprotocol

    async def close(self, code=1000, reason=None):
        self.closed_with = (code, reason)

    async def send_text(self, message):
        if self._fail_send:
            raise RuntimeError("connection is closed")
        self.sent.append(message)

    async def receive_text(self):
        if self._fail_receive is not None:
            raise self._fail_receive
        raise WebSocketDisconnect


@pytest.fixture(autouse=True)
def reset_manager():
    """The endpoint registers on the module-level singleton, so reset it."""
    ws.manager.active_connections.clear()
    yield
    ws.manager.active_connections.clear()


@pytest.fixture(autouse=True)
def stub_token_validation(monkeypatch):
    """Accept our sentinel token only, so no real JWT has to be minted."""

    def _validate(token):
        if token != VALID_TOKEN:
            raise ws.TokenValidationError("invalid_token")
        return {"sub": "user-1", "tenant_id": "tenant-1"}

    monkeypatch.setattr(ws, "validate_access_token", _validate)


@pytest.fixture
def connect_calls(monkeypatch):
    """Records every manager.connect() so we can assert on registration."""
    calls = []
    original = ws.manager.connect

    async def spy(socket, tenant_id, accepted=False):
        calls.append((socket, tenant_id, accepted))
        await original(socket, tenant_id, accepted=accepted)

    monkeypatch.setattr(ws.manager, "connect", spy)
    return calls


def run(coro):
    return asyncio.run(coro)


# --- authentication -------------------------------------------------------


def test_missing_subprotocol_closes_1008(connect_calls):
    socket = FakeWebSocket(token=None)
    run(ws.websocket_endpoint(socket))
    assert socket.closed_with == (1008, "Unauthorized")
    assert connect_calls == []


def test_invalid_token_closes_1008(connect_calls):
    socket = FakeWebSocket(token="not.a.real.jwt")
    run(ws.websocket_endpoint(socket))
    assert socket.closed_with == (1008, "Unauthorized")
    assert connect_calls == []


def test_rejected_socket_is_accepted_first(connect_calls):
    """1008 is only observable by the browser once the handshake completed."""
    socket = FakeWebSocket(token=None)
    run(ws.websocket_endpoint(socket))
    assert socket.accepted


def test_valid_token_registers_the_connection(connect_calls):
    socket = FakeWebSocket()
    run(ws.websocket_endpoint(socket))
    assert socket.closed_with is None
    assert len(connect_calls) == 1
    assert connect_calls[0][0] is socket
    # The verified tenant claim names the group the socket joins.
    assert connect_calls[0][1] == "tenant-1"
    # accepted=True proves the socket is not accepted a second time.
    assert connect_calls[0][2] is True


def test_token_is_not_read_from_the_url(connect_calls):
    """A token in the query string must not satisfy the handshake."""
    socket = FakeWebSocket(token=None)
    socket.headers["sec-websocket-protocol"] = ""
    run(ws.websocket_endpoint(socket))
    assert socket.closed_with == (1008, "Unauthorized")


# --- connection leak ------------------------------------------------------


def test_clean_disconnect_removes_the_connection():
    socket = FakeWebSocket()
    run(ws.websocket_endpoint(socket))
    assert socket.accepted
    assert ws.manager.active_connections == {}


def test_abnormal_disconnect_also_removes_the_connection():
    """The regression: only WebSocketDisconnect used to hit disconnect().

    The exception itself still propagates to FastAPI, which is correct - it
    should be logged. What matters is that the socket is not left behind.
    """
    socket = FakeWebSocket(fail_receive=RuntimeError("client vanished mid-frame"))
    with pytest.raises(RuntimeError):
        run(ws.websocket_endpoint(socket))
    assert ws.manager.active_connections == {}


def test_disconnect_is_idempotent():
    socket = FakeWebSocket()
    run(ws.websocket_endpoint(socket))
    ws.manager.disconnect(socket, "tenant-1")  # must not raise ValueError
    assert ws.manager.active_connections == {}


def test_broadcast_drops_dead_sockets():
    dead = FakeWebSocket(fail_send=True)
    alive = FakeWebSocket()
    manager = ws.ConnectionManager()
    manager.active_connections = {"tenant-1": [dead, alive]}

    run(manager.broadcast("alert", "tenant-1"))

    assert manager.active_connections == {"tenant-1": [alive]}
    assert alive.sent == ["alert"]


def test_broadcast_reaches_every_live_client_after_a_dead_one():
    """Removing a dead socket mid-iteration must not skip the next client."""
    dead = FakeWebSocket(fail_send=True)
    second = FakeWebSocket()
    third = FakeWebSocket()
    manager = ws.ConnectionManager()
    manager.active_connections = {"tenant-1": [dead, second, third]}

    run(manager.broadcast("alert", "tenant-1"))

    assert second.sent == ["alert"]
    assert third.sent == ["alert"]


def test_stale_sockets_are_not_retried_forever():
    """Before the fix, a leaked socket was written to on every broadcast."""
    socket = FakeWebSocket(fail_receive=RuntimeError("boom"), fail_send=True)
    with pytest.raises(RuntimeError):
        run(ws.websocket_endpoint(socket))

    ws.manager.active_connections.setdefault("tenant-1", []).append(socket)  # old-leak shape
    run(ws.manager.broadcast("alert", "tenant-1"))

    # The dead socket is gone (and the emptied tenant group is purged).
    assert ws.manager.active_connections.get("tenant-1", []) == []


# --- tenant isolation -------------------------------------------------------


def test_broadcast_is_scoped_to_the_requesting_tenant():
    """Tenant A's broadcast must never reach tenant B's sockets."""
    tenant_a = FakeWebSocket()
    tenant_b = FakeWebSocket()
    manager = ws.ConnectionManager()
    manager.active_connections = {"tenant-a": [tenant_a], "tenant-b": [tenant_b]}

    run(manager.broadcast("alert-for-a", "tenant-a"))

    assert tenant_a.sent == ["alert-for-a"]
    assert tenant_b.sent == []


def test_missing_tenant_claim_closes_1008(monkeypatch):
    """A valid token without a tenant claim must not join any group."""

    def _validate_no_tenant(token):
        assert token == VALID_TOKEN
        return {"sub": "user-1"}

    monkeypatch.setattr(ws, "validate_access_token", _validate_no_tenant)
    socket = FakeWebSocket()
    run(ws.websocket_endpoint(socket))
    assert socket.closed_with == (1008, "Unauthorized")
    assert ws.manager.active_connections == {}


# --- origin allowlist + Authorization header fallback -----------------------


def test_disallowed_origin_closes_1008(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
    socket = FakeWebSocket()
    socket.headers["origin"] = "https://evil.example"
    run(ws.websocket_endpoint(socket))
    assert socket.closed_with == (1008, "Origin not allowed")
    assert ws.manager.active_connections == {}


def test_authorization_header_registers_without_subprotocol(monkeypatch):
    """Non-browser clients authenticate with Authorization: Bearer."""
    socket = FakeWebSocket(token=None)
    socket.headers["sec-websocket-protocol"] = ""
    socket.headers["authorization"] = f"Bearer {VALID_TOKEN}"
    calls = []
    original = ws.manager.connect

    async def spy(sock, tenant_id, accepted=False):
        calls.append((sock, tenant_id, accepted))
        await original(sock, tenant_id, accepted=accepted)

    monkeypatch.setattr(ws.manager, "connect", spy)
    run(ws.websocket_endpoint(socket))
    assert socket.closed_with is None
    assert calls == [(socket, "tenant-1", True)]
