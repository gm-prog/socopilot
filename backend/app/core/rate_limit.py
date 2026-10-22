"""Shared SlowAPI rate limiter.

Client identity
---------------
``X-Forwarded-For`` and ``X-Real-IP`` are attacker-controlled unless the
immediate peer is a proxy we own, so they are honoured only when the direct
peer address matches ``TRUSTED_PROXY_IPS`` (comma-separated IPs/CIDRs, empty
by default). Everywhere else the key is the address the connection was
actually accepted from. Without this an unauthenticated client could mint an
unlimited number of fresh identities by rotating a request header, which would
make every limit below cosmetic.

Storage
-------
In-process memory. This does NOT coordinate across workers or replicas: with
N API replicas the effective limit is N x the configured value, and a restart
clears all counters. That is acceptable for the documented single-API-container
deployment (see docker/docker-compose.yml) and is deliberately not presented
as a shared limit. Before scaling out, point the limiter at shared Redis
storage (``RATELIMIT_STORAGE_URI``); the limiter already accepts a
``storage_uri`` and no call site has to change.
"""

import ipaddress
import os
from functools import lru_cache

from fastapi import Request
from slowapi import Limiter

from app.core.config import get_settings


@lru_cache(maxsize=8)
def _compiled_trusted(raw: str) -> tuple[object, ...]:
    """Parse TRUSTED_PROXY_IPS once per distinct value.

    Entries that parse as IP networks are matched by containment (so a CIDR
    covers a whole proxy subnet); anything else is kept verbatim and compared
    as an exact string, which keeps IPv6 literals and hostnames working.
    """
    compiled: list[object] = []
    for entry in (part.strip() for part in raw.split(",") if part.strip()):
        try:
            compiled.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            compiled.append(entry)
    return tuple(compiled)


def is_trusted_proxy(host: str | None) -> bool:
    """True when `host` is allowed to speak for the original client."""
    if not host:
        return False

    trusted = _compiled_trusted(getattr(get_settings(), "trusted_proxy_ips", "") or "")
    if not trusted:
        return False

    try:
        peer = ipaddress.ip_address(host)
    except ValueError:
        # Not a bare IP (hostname or unix socket path) — compare literally.
        return host in trusted

    for entry in trusted:
        if isinstance(entry, (ipaddress.IPv4Network, ipaddress.IPv6Network)):
            if peer.version == entry.version and peer in entry:
                return True
        elif host == entry:
            return True
    return False


def get_client_key(request: Request) -> str:
    """Return the rate-limit identity for a request. See module docstring."""
    direct_peer = request.client.host if request.client else "unknown"

    # Untrusted peer (or no trusted-proxy configuration): forwarded headers are
    # client-supplied, so identity is the peer we actually spoke to.
    if not is_trusted_proxy(direct_peer):
        return direct_peer

    # The peer is our own proxy, so its left-most entry is the real client.
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()

    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        return real_ip

    return direct_peer


def _auth_limit(default: str) -> str:
    """Return the effective limit for an auth endpoint.

    Tests issue many sequential auth calls within one minute; collapse the
    limit while running under pytest so the suite is not throttled. Tests that
    assert rate-limit behaviour override this to exercise real exhaustion.
    """
    if "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TESTING"):
        return "1000/minute"
    return default


limiter = Limiter(key_func=get_client_key, headers_enabled=True)

# Effective limits (see _auth_limit): enforced only outside test runs.
AUTH_LIMITS = {
    "login": lambda: _auth_limit("10/minute"),
    "register": lambda: _auth_limit("5/minute"),
    "refresh": lambda: _auth_limit("60/minute"),
}
