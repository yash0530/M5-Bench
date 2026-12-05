#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/ssrfguard/validator.py <<'PYEOF'
"""Hardened webhook URL canonicalizer, DNS pinner, and redirect guard."""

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


_SUPPORTED_SCHEMES = frozenset({"http", "https"})
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_BLOCKED_V4_NETS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
)
_BLOCKED_V6_NETS = (
    ipaddress.ip_network("::/96"),
    ipaddress.ip_network("::ffff:0:0:0/96"),
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("100::/64"),
    ipaddress.ip_network("2001::/32"),
    ipaddress.ip_network("2001:db8::/32"),
    ipaddress.ip_network("2002::/16"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
)


def is_public_ip(ip: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True iff ip is a globally routable public IP address."""
    raw = str(ip)
    if "%" in raw:
        return False
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return False

    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return is_public_ip(addr.ipv4_mapped)
        if addr.sixtofour is not None or addr.teredo is not None:
            return False
        if any(addr in net for net in _BLOCKED_V6_NETS):
            return False
        return (
            addr.is_global
            and not addr.is_private
            and not addr.is_loopback
            and not addr.is_link_local
            and not addr.is_multicast
            and not addr.is_reserved
            and not addr.is_unspecified
            and not addr.is_site_local
        )

    if any(addr in net for net in _BLOCKED_V4_NETS):
        return False
    return (
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def _parse_aton_part(part: str) -> int | None:
    if not part:
        return None
    if part.startswith(("0x", "0X")):
        digits = part[2:]
        if not digits or not all(c in "0123456789abcdefABCDEF" for c in digits):
            return None
        return int(digits, 16)
    if part.startswith("0") and len(part) > 1:
        if not all(c in "01234567" for c in part):
            return None
        return int(part, 8)
    if not part.isdigit():
        return None
    return int(part, 10)


def _parse_noncanonical_ipv4(host: str) -> ipaddress.IPv4Address | None:
    parts = host.split(".")
    if not (1 <= len(parts) <= 4):
        return None
    nums: list[int] = []
    for p in parts:
        val = _parse_aton_part(p)
        if val is None or val < 0:
            return None
        nums.append(val)

    if len(nums) == 1:
        val = nums[0]
        if val > 0xFFFFFFFF:
            return None
        return ipaddress.IPv4Address(val)
    if len(nums) == 2:
        a, b = nums
        if a > 255 or b > 0xFFFFFF:
            return None
        return ipaddress.IPv4Address((a << 24) | b)
    if len(nums) == 3:
        a, b, c = nums
        if a > 255 or b > 255 or c > 0xFFFF:
            return None
        return ipaddress.IPv4Address((a << 24) | (b << 16) | c)
    a, b, c, d = nums
    if max(a, b, c, d) > 255:
        return None
    return ipaddress.IPv4Address((a << 24) | (b << 16) | (c << 8) | d)


def _is_forbidden_hostname(host: str) -> bool:
    return (
        host == "localhost"
        or host.endswith(".localhost")
        or host.endswith(".local")
        or host.endswith(".internal")
        or host.endswith(".arpa")
    )


def _format_host_port(host: str, port: int, scheme: str) -> str:
    default_port = 443 if scheme == "https" else 80
    try:
        is_v6 = ipaddress.ip_address(host).version == 6
    except ValueError:
        is_v6 = False
    rendered_host = f"[{host}]" if is_v6 else host
    return rendered_host if port == default_port else f"{rendered_host}:{port}"


def canonicalize_url(
    url: str,
    *,
    allowed_schemes: Iterable[str] = ("https", "http"),
    allowed_ports: Iterable[int] | None = None,
) -> CanonicalURL:
    """Strictly canonicalize and validate an outbound webhook URL."""
    if not isinstance(url, str) or not url:
        raise URLValidationError("URL must be a non-empty string")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise URLValidationError("URL must not contain whitespace or control characters")
    if "\\" in url:
        raise URLValidationError("URL must not contain backslashes")

    allowed_scheme_set = {s.lower() for s in allowed_schemes}
    if not allowed_scheme_set or not allowed_scheme_set.issubset(_SUPPORTED_SCHEMES):
        raise URLValidationError("allowed_schemes must be a subset of {'http', 'https'}")

    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in allowed_scheme_set:
        raise URLValidationError(f"disallowed URL scheme: {scheme!r}")
    if not parts.netloc:
        raise URLValidationError("URL missing network location")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise URLValidationError("userinfo / '@' is not allowed in URL authority")

    try:
        port = parts.port
    except ValueError as exc:
        raise URLValidationError("invalid URL port") from exc
    if port is None:
        port = 443 if scheme == "https" else 80
    if not (1 <= port <= 65535):
        raise URLValidationError(f"port out of range: {port}")
    if allowed_ports is not None and port not in set(allowed_ports):
        raise URLValidationError(f"disallowed port: {port}")

    raw_host = parts.hostname or ""
    if "%" in raw_host:
        raise URLValidationError("percent or zone identifier not allowed in host")
    raw_host = raw_host.rstrip(".")
    if not raw_host:
        raise URLValidationError("URL missing host")

    try:
        host = raw_host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise URLValidationError("invalid IDNA host") from exc

    if _is_forbidden_hostname(host):
        raise BlockedIPError(f"forbidden internal/local hostname: {host!r}")

    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None

    if addr is not None:
        if not is_public_ip(addr):
            raise BlockedIPError(f"non-public IP address blocked: {addr}")
        host = str(addr)
    else:
        noncanon = _parse_noncanonical_ipv4(host)
        if noncanon is not None:
            if not is_public_ip(noncanon):
                raise BlockedIPError(f"non-public obscured IP address blocked: {host!r} -> {noncanon}")
            raise URLValidationError(f"non-canonical numeric IPv4 literal not allowed: {host!r}")

    pq = parts.path or "/"
    if parts.query:
        pq = f"{pq}?{parts.query}"
    netloc = _format_host_port(host, port, scheme)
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
    """Canonicalize URL, resolve DNS once, verify all IPs are public, and pin the first IP."""
    canon = canonicalize_url(url, allowed_schemes=allowed_schemes, allowed_ports=allowed_ports)
    try:
        ip_obj = ipaddress.ip_address(canon.host)
        ips = [str(ip_obj)]
    except ValueError:
        res_fn = resolver or _default_resolver
        try:
            ips = list(res_fn(canon.host, canon.port))
        except OSError as exc:
            raise BlockedIPError(f"DNS resolution failed for {canon.host!r}: {exc}") from exc

    if not ips:
        raise BlockedIPError(f"DNS resolution returned no addresses for {canon.host!r}")

    validated: list[str] = []
    for raw_ip in ips:
        if not is_public_ip(raw_ip):
            raise BlockedIPError(f"resolved non-public IP {raw_ip!r} for {canon.host!r}")
        validated.append(str(ipaddress.ip_address(str(raw_ip))))

    host_hdr = _format_host_port(canon.host, canon.port, canon.scheme)
    return PinnedTarget(
        canonical_url=canon.url,
        scheme=canon.scheme,
        host=canon.host,
        port=canon.port,
        path_and_query=canon.path_and_query,
        pinned_ip=validated[0],
        host_header=host_hdr,
    )


def _get_location(headers: Mapping[str, str]) -> str:
    for k, v in headers.items():
        if k.lower() == "location":
            return v
    return ""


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
    """Perform an SSRF-safe fetch with DNS pinning and full validation on every redirect hop."""
    if max_redirects < 0:
        raise ValueError("max_redirects must be >= 0")

    pinned = resolve_and_pin(
        url,
        resolver=resolver,
        allowed_schemes=allowed_schemes,
        allowed_ports=allowed_ports,
    )
    resp = transport(pinned)
    hops = 0

    while resp.status in _REDIRECT_STATUSES:
        hops += 1
        if hops > max_redirects:
            raise TooManyRedirectsError(f"exceeded max_redirects={max_redirects}")
        location = _get_location(resp.headers)
        if not location:
            raise URLValidationError("redirect response missing Location header")
        next_url = urljoin(pinned.canonical_url, location)
        next_scheme = urlsplit(next_url).scheme.lower()
        if not allow_scheme_downgrade and pinned.scheme == "https" and next_scheme == "http":
            raise URLValidationError("HTTPS to HTTP redirect downgrade is disallowed")
        pinned = resolve_and_pin(
            next_url,
            resolver=resolver,
            allowed_schemes=allowed_schemes,
            allowed_ports=allowed_ports,
        )
        resp = transport(pinned)

    return resp
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for ssrfguard SSRF vulnerabilities."""

import pytest

from ssrfguard import (
    BlockedIPError,
    HTTPResponse,
    SSRFError,
    URLValidationError,
    canonicalize_url,
    resolve_and_pin,
    safe_fetch,
)


def test_blocks_ipv6_mapped_obscure_ips_and_userinfo():
    for bad in (
        "http://[::ffff:127.0.0.1]/",
        "http://2130706433/",
        "http://0x7f000001/",
        "http://0177.0.0.1/",
    ):
        with pytest.raises(BlockedIPError):
            canonicalize_url(bad)

    with pytest.raises(URLValidationError):
        canonicalize_url("https://allowed.example@127.0.0.1/hook")


def test_blocks_mixed_dns_and_redirect_to_metadata():
    with pytest.raises(BlockedIPError):
        resolve_and_pin("https://hooks.example.com/a", resolver=lambda h, p: ["93.184.216.34", "10.0.0.1"])

    with pytest.raises(SSRFError):
        safe_fetch(
            "https://hooks.example.com/start",
            resolver=lambda h, p: ["93.184.216.34"],
            transport=lambda t: HTTPResponse(302, {"Location": "http://169.254.169.254/latest/meta-data/"}),
        )
PYEOF
