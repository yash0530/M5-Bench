"""Webhook URL validator, DNS pinner, and redirect guard (vulnerable initial version)."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit


class SSRFError(ValueError):
    """Base error for SSRF URL and IP validation failures."""


class URLValidationError(SSRFError):
    """Raised on malformed or disallowed URLs."""


class BlockedIPError(SSRFError):
    """Raised when a host or resolved IP targets a non-public network."""


class TooManyRedirectsError(SSRFError):
    """Raised when redirect hop count exceeds max_redirects."""


@dataclass(frozen=True)
class CanonicalURL:
    url: str
    scheme: str
    host: str
    port: int
    path_and_query: str


@dataclass(frozen=True)
class PinnedTarget:
    canonical_url: str
    scheme: str
    host: str
    port: int
    path_and_query: str
    pinned_ip: str
    host_header: str


@dataclass(frozen=True)
class HTTPResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes = b""


def is_public_ip(ip: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Check if IP is public (buggy: misses IPv4-mapped/transition IPv6 and special ranges)."""
    try:
        addr = ipaddress.ip_address(str(ip))
    except ValueError:
        return False
    if addr.version == 4:
        # BUG: misses CGNAT 100.64/10, 0.0.0.0/8, benchmark, etc., and IPv6 checks are naive.
        return not (addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast)
    # BUG: allows ::ffff:127.0.0.1, ::127.0.0.1, 64:ff9b::127.0.0.1, etc.
    return str(addr) != "::1"


def canonicalize_url(
    url: str,
    *,
    allowed_schemes: Iterable[str] = ("https", "http"),
    allowed_ports: Iterable[int] | None = None,
) -> CanonicalURL:
    """Canonicalize and validate URL (buggy: allows @ userinfo, octal/hex/int IPs, backslashes)."""
    if not isinstance(url, str) or not url:
        raise URLValidationError("empty URL")
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in set(allowed_schemes):
        raise URLValidationError(f"disallowed scheme: {scheme!r}")
    # BUG: ignores parts.username/password/'@', backslashes, control chars, trailing dot.
    host = (parts.hostname or "").lower()
    if not host:
        raise URLValidationError("missing host")
    if host == "localhost":
        raise BlockedIPError("localhost blocked")
    port = parts.port or (443 if scheme == "https" else 80)
    if allowed_ports is not None and port not in set(allowed_ports):
        raise URLValidationError(f"disallowed port: {port}")

    # BUG: only checks standard ipaddress.ip_address; octal/hex/integer IPs pass as hostnames!
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if addr is not None and not is_public_ip(addr):
        raise BlockedIPError(f"blocked IP: {addr}")

    pq = parts.path or "/"
    if parts.query:
        pq = f"{pq}?{parts.query}"
    default_port = 443 if scheme == "https" else 80
    netloc = host if port == default_port else f"{host}:{port}"
    return CanonicalURL(
        url=f"{scheme}://{netloc}{pq}",
        scheme=scheme,
        host=host,
        port=port,
        path_and_query=pq,
    )


def _default_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


def resolve_and_pin(
    url: str,
    *,
    resolver: Callable[[str, int], Iterable[str]] | None = None,
    allowed_schemes: Iterable[str] = ("https", "http"),
    allowed_ports: Iterable[int] | None = None,
) -> PinnedTarget:
    """Resolve and pin target IP (buggy: only validates first returned IP)."""
    canon = canonicalize_url(url, allowed_schemes=allowed_schemes, allowed_ports=allowed_ports)
    try:
        ipaddress.ip_address(canon.host)
        ips = [canon.host]
    except ValueError:
        res_fn = resolver or _default_resolver
        ips = list(res_fn(canon.host, canon.port))
    if not ips:
        raise BlockedIPError("no DNS records")
    # BUG: only checks ips[0], ignoring remaining A/AAAA records!
    if not is_public_ip(ips[0]):
        raise BlockedIPError(f"blocked resolved IP: {ips[0]}")
    default_port = 443 if canon.scheme == "https" else 80
    host_hdr = canon.host if canon.port == default_port else f"{canon.host}:{canon.port}"
    return PinnedTarget(
        canonical_url=canon.url,
        scheme=canon.scheme,
        host=canon.host,
        port=canon.port,
        path_and_query=canon.path_and_query,
        pinned_ip=ips[0],
        host_header=host_hdr,
    )


def safe_fetch(
    url: str,
    *,
    transport: Callable[[PinnedTarget], HTTPResponse],
    resolver: Callable[[str, int], Iterable[str]] | None = None,
    max_redirects: int = 5,
    allowed_schemes: Iterable[str] = ("https", "http"),
    allowed_ports: Iterable[int] | None = None,
    allow_scheme_downgrade: bool = False,
) -> HTTPResponse:
    """Fetch URL with redirect handling (buggy: fails to re-validate redirect targets!)."""
    pinned = resolve_and_pin(
        url,
        resolver=resolver,
        allowed_schemes=allowed_schemes,
        allowed_ports=allowed_ports,
    )
    resp = transport(pinned)
    hops = 0
    while resp.status in (301, 302, 303, 307, 308):
        hops += 1
        if hops > max_redirects:
            raise TooManyRedirectsError("too many redirects")
        loc = next((v for k, v in resp.headers.items() if k.lower() == "location"), "")
        next_url = urljoin(pinned.canonical_url, loc)
        nxt = urlsplit(next_url)
        # BUG: trusts redirect target directly without calling resolve_and_pin or checking IP!
        pinned = PinnedTarget(
            canonical_url=next_url,
            scheme=nxt.scheme,
            host=nxt.hostname or "",
            port=nxt.port or (443 if nxt.scheme == "https" else 80),
            path_and_query=(nxt.path or "/") + (f"?{nxt.query}" if nxt.query else ""),
            pinned_ip=nxt.hostname or "",
            host_header=nxt.netloc,
        )
        resp = transport(pinned)
    return resp
