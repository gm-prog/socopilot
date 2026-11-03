from typing import List

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
import structlog

from app.core.config import get_settings
from app.core.security import TokenValidationError, validate_access_token

logger = structlog.get_logger(__name__)
router = APIRouter(tags=["websockets"])


class ConnectionManager:
    """Connection registry partitioned by tenant.

    broadcast() is tenant-scoped by construction: a caller must name the
    tenant whose connections receive the message, so one tenant's alerts can
    never fan out to another tenant's sockets.
    """

    def __init__(self):
        self.active_connections: dict[str, List[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, tenant_id: str, accepted: bool = False):
        # The endpoint accepts before it authenticates, so that the browser
        # can observe the 1008 close code. It then registers the already
        # accepted socket here instead of accepting a second time.
        if not accepted:
            await websocket.accept()
        self.active_connections.setdefault(tenant_id, []).append(websocket)
        logger.info(
            "websocket_client_connected",
            tenant_id=tenant_id,
            count=len(self.active_connections[tenant_id]),
        )

    def disconnect(self, websocket: WebSocket, tenant_id: str):
        connections = self.active_connections.get(tenant_id, [])
        try:
            connections.remove(websocket)
        except ValueError:
            # Already removed - nothing to log, nothing to do.
            return
        if not connections:
            self.active_connections.pop(tenant_id, None)
        logger.info("websocket_client_disconnected", tenant_id=tenant_id)

    async def broadcast(self, message: str, tenant_id: str):
        # Iterate a copy: disconnect() mutates the list, and removing an
        # entry while walking it would skip the next client.
        for connection in list(self.active_connections.get(tenant_id, [])):
            try:
                await connection.send_text(message)
            except Exception:
                # Dead socket - drop it rather than write to it forever.
                self.disconnect(connection, tenant_id)


manager = ConnectionManager()

AUTH_SUBPROTOCOL = "access_token"


def _offered_subprotocols(websocket: WebSocket) -> list[str]:
    return [
        part.strip()
        for part in websocket.headers.get("sec-websocket-protocol", "").split(",")
        if part.strip()
    ]


def _token_from_authorization_header(websocket: WebSocket) -> str | None:
    """Non-browser clients may authenticate with Authorization: Bearer."""
    header = websocket.headers.get("authorization", "")
    if header.startswith("Bearer "):
        return header[len("Bearer "):].strip() or None
    return None


def _origin_allowed(origin: str | None) -> bool:
    """Browser origins must be on the configured allowlist; no Origin means a
    non-browser client, which is authenticated by token anyway."""
    if origin is None:
        return True
    return origin in set(get_settings().cors_origins)


def _token_from_subprotocols(websocket: WebSocket) -> str | None:
    """Read the token the browser sent as a WebSocket subprotocol.

    A browser WebSocket cannot set an Authorization header, and putting the
    token in the query string would leak it into every access log. The client
    connects with new WebSocket(url, ['access_token', token]), which arrives
    as "Sec-WebSocket-Protocol: access_token, <jwt>".
    """
    requested = websocket.headers.get("sec-websocket-protocol", "")
    parts = [part.strip() for part in requested.split(",") if part.strip()]
    if len(parts) >= 2 and parts[0] == AUTH_SUBPROTOCOL:
        return parts[1]
    return None


@router.websocket("/ws/alerts")
async def websocket_endpoint(websocket: WebSocket):
    # Accept before authenticating. A close code is only visible to the
    # browser once the handshake has completed, and the client relies on
    # 1008 to decide whether to refresh its token and reconnect. Echo only
    # the non-secret "access_token" marker, never the JWT.
    offered = _offered_subprotocols(websocket)
    await websocket.accept(
        subprotocol=AUTH_SUBPROTOCOL if AUTH_SUBPROTOCOL in offered else None
    )

    origin = websocket.headers.get("origin")
    if not _origin_allowed(origin):
        logger.info("alerts_socket_origin_rejected", origin=origin)
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Origin not allowed")
        return

    token = _token_from_subprotocols(websocket) or _token_from_authorization_header(websocket)
    if not token:
        logger.info("alerts_socket_auth_failed", reason="missing_token")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    try:
        payload = validate_access_token(token)
    except TokenValidationError as exc:
        logger.info("alerts_socket_auth_failed", reason=exc.reason)
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    # Fail closed: without a verified tenant claim there is no group this
    # connection may join.
    tenant_id = str(payload.get("tenant_id") or "")
    if not tenant_id:
        logger.info("alerts_socket_auth_failed", reason="missing_tenant_claim")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    await manager.connect(websocket, tenant_id, accepted=True)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect(websocket, tenant_id)
