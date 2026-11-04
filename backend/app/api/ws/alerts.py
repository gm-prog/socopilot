"""WebSocket endpoint for realtime alert updates.

Authentication contract (browser path): the client connects with
``new WebSocket(url, ["access_token", token])`` so the JWT travels as a
WebSocket subprotocol header instead of a URL query parameter (query strings
end up in reverse-proxy access logs). Non-browser clients may use the
``Authorization: Bearer`` header. A token in the query string is deliberately
NOT read. Browser Origin headers are validated against the configured
allowlist (``Settings.cors_origins``); unknown origins are closed with 1008
before any tenant-scoped payload is sent.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, WebSocket, status
from starlette.websockets import WebSocketDisconnect

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import TokenValidationError, validate_access_token
from app.realtime.alerts import AlertsWebSocketManager

router = APIRouter(tags=["alerts-ws"])
logger = get_logger(__name__)

AUTH_SUBPROTOCOL = "access_token"


def _token_from_subprotocols(websocket: WebSocket) -> str | None:
    """Read the token the browser sent as a WebSocket subprotocol.

    The client connects with new WebSocket(url, ["access_token", token]),
    which arrives as "Sec-WebSocket-Protocol: access_token, <jwt>", and the
    server authenticates with that JWT. The handshake negotiates only the
    non-secret "access_token" marker; the JWT itself is never selected or
    reflected in the response (see alerts_socket's accept() call).
    """
    requested = websocket.headers.get("sec-websocket-protocol", "")
    parts = [part.strip() for part in requested.split(",") if part.strip()]
    if len(parts) >= 2 and parts[0] == AUTH_SUBPROTOCOL:
        return parts[1]
    return None


def _token_from_authorization_header(websocket: WebSocket) -> str | None:
    """Non-browser clients may authenticate with Authorization: Bearer."""
    header = websocket.headers.get("authorization", "")
    if header.startswith("Bearer "):
        return header[len("Bearer "):].strip() or None
    return None


def _origin_allowed(origin: str | None) -> bool:
    """Browser origins must be on the configured allowlist.

    Absent Origin means a non-browser client (server-to-server), which is
    authenticated by token anyway.
    """
    if origin is None:
        return True
    return origin in set(get_settings().cors_origins)


@router.websocket("/ws/alerts")
async def alerts_socket(websocket: WebSocket) -> None:
    manager: AlertsWebSocketManager = websocket.app.state.alerts_ws_manager
    # Browser negotiation: echo only the non-secret "access_token" marker the
    # client offered - never the JWT that follows it in the protocol list.
    offered = [
        part.strip()
        for part in websocket.headers.get("sec-websocket-protocol", "").split(",")
        if part.strip()
    ]
    await websocket.accept(
        subprotocol=AUTH_SUBPROTOCOL if AUTH_SUBPROTOCOL in offered else None
    )

    origin = websocket.headers.get("origin")
    if not _origin_allowed(origin):
        logger.info("alerts_socket_origin_rejected", origin=origin)
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Origin not allowed")
        return

    token = _token_from_subprotocols(websocket) or _token_from_authorization_header(websocket)
    try:
        payload = validate_access_token(token)
    except TokenValidationError as exc:
        logger.info("alerts_socket_auth_failed", reason=exc.reason)
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    tenant_id = str(payload.get("tenant_id") or "")
    if not tenant_id:
        # Fail closed: a token without a tenant claim must not join a group.
        logger.info("alerts_socket_auth_failed", reason="missing_tenant_claim")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    await manager.connect(tenant_id, websocket, accepted=True)
    logger.info("alerts_socket_connected", tenant_id=tenant_id)

    try:
        while True:
            raw = await websocket.receive_text()
            if raw == "ping":
                await websocket.send_text("pong")
                continue

            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                logger.debug("alerts_socket_invalid_json", tenant_id=tenant_id)
                continue

            if isinstance(message, dict) and message.get("type") == "PING":
                await websocket.send_json({"type": "PONG"})
    except WebSocketDisconnect:
        logger.info("alerts_socket_disconnected", tenant_id=tenant_id, reason="client_disconnect")
    except Exception as exc:
        logger.warning("alerts_socket_disconnected", error=str(exc), tenant_id=tenant_id)
    finally:
        await manager.disconnect(tenant_id, websocket)
