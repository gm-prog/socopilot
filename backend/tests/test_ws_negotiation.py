"""Real-ASGI WebSocket negotiation regression tests.

These drive the actual ASGI protocol: the client offers
``Sec-WebSocket-Protocol: access_token, <token>`` exactly like the browser
and the assertions cover the raw protocol messages.

Required regression: the server must select the non-secret "access_token"
marker in the handshake. Selecting nothing makes the browser handshake fail
whenever the client supplies a protocol list; echoing the JWT itself would
leak the token into the negotiated response subprotocol.

A minimal raw-ASGI driver is used instead of TestClient because the
accept-then-close authentication pattern (accept first so the browser can
observe the 1008 policy close) is not reliably observable through the
TestClient's emulated session, while the fake-socket suites
(test_ws_leak.py / test_ws_alerts_root.py) already pin the exact 1008 codes.
"""

import asyncio
from pathlib import Path
from unittest.mock import MagicMock

import pytest

backend = Path(__file__).resolve().parents[1]
if str(backend) not in str(__import__("sys").path):
    import sys

    sys.path.insert(0, str(backend))

from app.api.v1 import websocket as v1_ws  # noqa: E402
from app.api.ws import alerts as root_ws  # noqa: E402

VALID_TOKEN = "good.jwt.token"


class RecordingManager:
    async def connect(self, tenant_id, websocket, *, accepted=False):
        self.connected = getattr(self, "connected", [])
        self.connected.append((tenant_id, websocket))

    async def disconnect(self, tenant_id, websocket):
        return None


def _stub_v1_validation(monkeypatch, validator=None):
    def _default(token):
        if token != VALID_TOKEN:
            raise v1_ws.TokenValidationError("invalid_token")
        return {"sub": "user-1", "tenant_id": "tenant-1"}

    def _validate(token):
        return (validator or _default)(token)

    monkeypatch.setattr(v1_ws, "validate_access_token", _validate)


def _stub_root_validation(monkeypatch, validator=None):
    def _default(token):
        if token != VALID_TOKEN:
            raise root_ws.TokenValidationError("invalid_token")
        return {"sub": "user-1", "tenant_id": "tenant-1"}

    def _validate(token):
        return (validator or _default)(token)

    monkeypatch.setattr(root_ws, "validate_access_token", _validate)


def _v1_app(monkeypatch, validator=None):
    _stub_v1_validation(monkeypatch, validator)
    from fastapi import FastAPI

    app = FastAPI()
    # Production mounts the v1 router under the /api/v1 prefix.
    app.include_router(v1_ws.router, prefix="/api/v1")
    return app


def _root_app(monkeypatch, validator=None):
    _stub_root_validation(monkeypatch, validator)
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(root_ws.router)
    manager = RecordingManager()
    app.state.alerts_ws_manager = manager
    return app, manager


def _protocol_header(subprotocols):
    value = ", ".join(subprotocols)
    return [(b"sec-websocket-protocol", value.encode())] if value else []


def run_ws(app, path, headers=None, subprotocols=None, incoming_texts=()):
    """Drive one raw-ASGI websocket conversation and record what the app sent.

    Returns (app_messages, negotiated_subprotocol, close_message_or_None).
    """
    sent = []
    incoming = list(incoming_texts)
    headers = list(headers or []) + _protocol_header(subprotocols or [])
    scope = {
        "type": "websocket",
        "path": path,
        "headers": headers,
        "query_string": b"",
        "root_path": "",
        "client": ("testclient", 1234),
    }
    step = {"n": 0}

    async def receive():
        if step["n"] == 0:
            step["n"] += 1
            return {"type": "websocket.connect"}
        if incoming:
            return {"type": "websocket.receive", "text": incoming.pop(0)}
        return {"type": "websocket.disconnect", "code": 1000}

    async def send(message):
        sent.append(message)

    async def runner():
        await app(scope, receive, send)

    asyncio.run(runner())

    accept = next((m for m in sent if m["type"] == "websocket.accept"), None)
    close = next((m for m in sent if m["type"] == "websocket.close"), None)
    negotiated = accept.get("subprotocol") if accept else None
    return sent, negotiated, close


@pytest.fixture(autouse=True)
def _clean_v1_registry():
    v1_ws.manager.active_connections.clear()
    yield
    v1_ws.manager.active_connections.clear()


def _spy_v1_registrations():
    """Record (tenant_id, accepted) for every connect call on the real
    module-level manager, without depending on the endpoint's finally-block
    cleanup ordering."""
    recorded = []
    original = v1_ws.manager.connect

    async def spy(websocket, tenant_id, *, accepted=False):
        recorded.append((tenant_id, accepted))
        await original(websocket, tenant_id, accepted=accepted)

    v1_ws.manager.connect = spy
    return recorded


# --- the required regression: negotiated subprotocol ------------------------


def test_v1_negotiates_access_token_marker_and_registers(monkeypatch):
    app = _v1_app(monkeypatch)
    registered = _spy_v1_registrations()
    sent, negotiated, close = run_ws(
        app, "/api/v1/ws/alerts", subprotocols=["access_token", VALID_TOKEN]
    )
    # The non-secret marker is selected; the JWT itself is never echoed into
    # the negotiated response subprotocol.
    assert negotiated == "access_token"
    assert negotiated != VALID_TOKEN
    assert all(VALID_TOKEN not in str(m) for m in sent)
    assert close is None  # handshake completed; connection stayed open
    assert registered == [("tenant-1", True)]


def test_root_negotiates_access_token_marker_and_registers(monkeypatch):
    app, manager = _root_app(monkeypatch)
    sent, negotiated, close = run_ws(
        app, "/ws/alerts", subprotocols=["access_token", VALID_TOKEN]
    )
    assert negotiated == "access_token"
    assert negotiated != VALID_TOKEN
    assert all(VALID_TOKEN not in str(m) for m in sent)
    assert close is None
    assert manager.connected and manager.connected[0][0] == "tenant-1"


def test_v1_without_marker_negotiates_nothing_but_header_auth_still_works(monkeypatch):
    """Non-browser clients (no subprotocols, Authorization header) complete a
    normal handshake with no negotiated subprotocol."""
    app = _v1_app(monkeypatch)
    registered = _spy_v1_registrations()
    sent, negotiated, close = run_ws(
        app,
        "/api/v1/ws/alerts",
        headers=[(b"authorization", f"Bearer {VALID_TOKEN}".encode())],
    )
    assert negotiated is None
    assert close is None
    assert registered == [("tenant-1", True)]


def test_root_without_marker_negotiates_nothing_but_header_auth_still_works(monkeypatch):
    app, manager = _root_app(monkeypatch)
    sent, negotiated, close = run_ws(
        app,
        "/ws/alerts",
        headers=[(b"authorization", f"Bearer {VALID_TOKEN}".encode())],
    )
    assert negotiated is None
    assert close is None
    assert manager.connected and manager.connected[0][0] == "tenant-1"


# --- reject paths at the real protocol level (exact policy close) -----------


def test_v1_invalid_token_closes_1008_and_registers_nothing(monkeypatch):
    app = _v1_app(monkeypatch)
    _, negotiated, close = run_ws(
        app, "/api/v1/ws/alerts", subprotocols=["access_token", "forged.jwt"]
    )
    assert close is not None and close["code"] == 1008
    assert "tenant-1" not in v1_ws.manager.active_connections


def test_root_invalid_token_closes_1008_and_registers_nothing(monkeypatch):
    app, manager = _root_app(monkeypatch)
    _, negotiated, close = run_ws(
        app, "/ws/alerts", subprotocols=["access_token", "forged.jwt"]
    )
    assert close is not None and close["code"] == 1008
    assert not getattr(manager, "connected", [])


def test_v1_missing_tenant_claim_closes_1008(monkeypatch):
    def _no_tenant(token):
        assert token == VALID_TOKEN
        return {"sub": "user-1"}

    app = _v1_app(monkeypatch, validator=_no_tenant)
    registered = _spy_v1_registrations()
    _, _, close = run_ws(
        app, "/api/v1/ws/alerts", subprotocols=["access_token", VALID_TOKEN]
    )
    assert close is not None and close["code"] == 1008
    assert registered == []


def test_v1_wrong_prefix_is_not_the_registered_route(monkeypatch):
    """Mount guard: the v1 router must be reachable under the production
    /api/v1 prefix; a bare /ws/alerts must NOT hit the authenticated v1
    endpoint (a silent route drift would register unauthenticated sockets)."""
    app = _v1_app(monkeypatch)
    registered = _spy_v1_registrations()
    sent, negotiated, close = run_ws(app, "/ws/alerts", subprotocols=["access_token", VALID_TOKEN])
    assert negotiated is None
    assert registered == []
    # Whatever code the framework picks for an unmatched route, the secured
    # endpoint must never have completed a handshake on the wrong prefix.
    assert all(m["type"] != "websocket.accept" for m in sent)


def test_v1_disallowed_origin_closes_1008(monkeypatch):
    app = _v1_app(monkeypatch)
    _, _, close = run_ws(
        app,
        "/api/v1/ws/alerts",
        headers=[(b"origin", b"https://evil.example")],
        subprotocols=["access_token", VALID_TOKEN],
    )
    assert close is not None and close["code"] == 1008
    assert close["reason"] == "Origin not allowed"
    assert v1_ws.manager.active_connections == {}
