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

When the peer IS trusted, the client identity is resolved from the
``X-Forwarded-For`` header, and the resolution depends on the topology:

*Current Compose deployment (one proxy hop).* The Compose nginx
(``docker/nginx/frontend.conf``) is the outermost, internet-facing proxy and
it OVERWRITES the header with ``$remote_addr``. The API therefore receives
exactly one normalized value -- the address our own proxy observed -- and
that single entry is the client identity. Nothing the client sent survives
the edge.

*Generic multi-hop / appending topology.* A controlled proxy that is not the
outermost hop APPENDS the address it observed (``$proxy_add_x_forwarded_for``
style), so the leftmost chain entries predate our proxies and are the ones a
client may have forged. There the identity is the RIGHTMOST UNTRUSTED entry
of the chain: walking right to left, skipping only addresses
``TRUSTED_PROXY_IPS`` vouches for, lands on what our own innermost proxy
observed. See ``client_from_forwarded_chain``. This appending arrangement is
NOT the current Compose nginx configuration; the resolver supports it for
other controlled proxy topologies.

The operator must configure
``TRUSTED_PROXY_IPS`` to cover exactly the proxies that are the sole ingress
to the API; with the default (empty) every client behind the proxy shares the
proxy's single bucket -- restrictive, never permissive. Direct-to-API access
(compose publishes :8000) is unaffected: the client connects itself, is
untrusted, and is keyed on its own address.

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
def _compiled_trusted(raw: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """Parse TRUSTED_PROXY_IPS once per distinct value.

    Accepts single addresses and CIDR networks (an entry without a prefix
    length becomes a host network, so exact addresses and subnets compose).
    Entries that parse as neither are DROPPED rather than kept: a malformed
    configuration must fail towards "no trust", never towards matching a peer
    it was never meant to match. Peers are always IP addresses (the ASGI
    server fills request.client from the socket), so string entries could
    never legitimately match anything anyway.
    """
    compiled: list = []
    for entry in (part.strip() for part in raw.split(",") if part.strip()):
        try:
            compiled.append(ipaddress.ip_network(entry, strict=False))
            continue
        except ValueError:
            pass
        try:
            addr = ipaddress.ip_address(entry)
        except ValueError:
            continue  # malformed entry: inert
        compiled.append(ipaddress.ip_network(f"{addr}/{addr.max_prefixlen}"))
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
        # Peers are socket addresses; a non-IP peer string is never trusted.
        return False

    return any(
        peer.version == entry.version and peer in entry for entry in trusted
    )


def _addr_is_trusted(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    trusted = _compiled_trusted(getattr(get_settings(), "trusted_proxy_ips", "") or "")
    return any(
        addr.version == entry.version and addr in entry for entry in trusted
    )


def client_from_forwarded_chain(chain: str) -> str | None:
    """Rightmost address in an X-Forwarded-For chain that we do not trust.

    Generic appended-chain semantics. A proxy that APPENDS the address it saw
    (``$proxy_add_x_forwarded_for`` style) puts the newest entry rightmost, so
    the rightmost entry is the hop closest to us and the leftmost entries are
    the oldest -- and the only ones a client can forge outright. In a trusted
    multi-hop chain, a client sending a forged ``X-Forwarded-For: 1.2.3.4``
    arrives here as ``1.2.3.4, <real client>, <inner proxy>``: walking right
    to left and skipping only the addresses TRUSTED_PROXY_IPS vouches for
    steps over the inner proxy's own entry and selects the rightmost entry no
    trusted hop vouches for -- the address our own innermost proxy observed
    the connection coming from. Taking the leftmost entry instead (an earlier
    version of this code) would let the client mint a fresh rate-limit
    identity per request.

    This resolver is topology-generic and is NOT a description of the current
    Compose nginx: ``docker/nginx/frontend.conf`` is the outermost edge and
    OVERWRITES X-Forwarded-For with ``$remote_addr``, so under the current
    deployment the header arrives as a single normalized value and the walk
    simply returns it. The rightmost-untrusted logic remains useful for other
    controlled proxy topologies (an appending proxy of ours behind another
    ingress of ours, for example).

    Entries that do not parse as IP addresses fail closed: they cannot be
    vouched for by anything we trust, so the chain is discarded (the caller
    falls back to the direct peer) rather than letting a request adopt an
    attacker-chosen string as its identity. Same when every entry is trusted
    or the chain is empty -- then we know nothing beyond the peer.
    """
    for raw_entry in reversed(chain.split(",")):
        entry = raw_entry.strip()
        if not entry:
            continue
        try:
            addr = ipaddress.ip_address(entry)
        except ValueError:
            return None
        if _addr_is_trusted(addr):
            continue
        return entry
    return None


def get_client_key(request: Request) -> str:
    """Return the rate-limit identity for a request. See module docstring."""
    direct_peer = request.client.host if request.client else "unknown"

    # Untrusted peer (or no trusted-proxy configuration): forwarded headers are
    # client-supplied, so identity is the peer we actually spoke to.
    if not is_trusted_proxy(direct_peer):
        return direct_peer

    # The peer is one of our own proxies. It appended the address it saw, so
    # the rightmost untrusted entry is the best-supported client identity.
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        client = client_from_forwarded_chain(forwarded_for)
        if client is not None:
            return client

    # Fallback when the proxy sent no usable X-Forwarded-For. The deployed
    # nginx overwrites X-Real-IP with $remote_addr, so it is trustworthy from
    # a trusted peer; it must still parse as an address or we ignore it.
    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        candidate = real_ip.strip()
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            return direct_peer
        return candidate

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
