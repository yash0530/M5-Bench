# ssrfguard

Hardened Python 3.12 stdlib-only outbound webhook URL canonicalizer, DNS-pinned
IP validator, and redirect guard.

## Exceptions

All rejections inherit from `SSRFError(ValueError)`:

- `URLValidationError(SSRFError)`
- `BlockedIPError(SSRFError)`
- `TooManyRedirectsError(SSRFError)`

## Data Models

```python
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
```

## Public API

### `is_public_ip(ip: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool`

Returns `True` only if `ip` is a globally routable public IP address:

- Reject strings containing `%` (IPv6 zone IDs).
- Reject non-global, private, loopback, link-local, multicast, reserved,
  unspecified, and site-local addresses.
- Reject CGNAT (`100.64.0.0/10`), `0.0.0.0/8`, `192.0.0.0/24`, documentation
  ranges (`192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`,
  `2001:db8::/32`), benchmarking (`198.18.0.0/15`), ULA (`fc00::/7`),
  link-local (`fe80::/10`), multicast (`224.0.0.0/4`, `ff00::/8`).
- Reject IPv6 transition/translation mechanisms (`::/96` IPv4-compatible,
  `::ffff:0:0:0/96` SIIT, `64:ff9b::/96` and `64:ff9b:1::/48` NAT64,
  `100::/64` discard, `2001::/32` Teredo, `2002::/16` 6to4).
- Unwrap IPv4-mapped IPv6 (`::ffff:0:0/96`, `ip.ipv4_mapped`) and recursively
  validate the embedded IPv4 address.

### `canonicalize_url(url: str, *, allowed_schemes: Iterable[str] = ("https", "http"), allowed_ports: Iterable[int] | None = None) -> CanonicalURL`

- Reject non-string, empty, control characters (`ord < 32` or `127`),
  whitespace, and backslashes (`\`) with `URLValidationError`.
- Scheme must be in `allowed_schemes` (normalized lowercase; only `http`/`https`
  supported).
- Reject `@`, `username`, or `password` in authority (`URLValidationError`).
- Reject `%` in host, invalid/out-of-range ports, or disallowed `allowed_ports`
  (`URLValidationError`).
- Strip trailing dot from host, IDNA-normalize to lowercase ASCII, and reject
  `localhost`, `*.localhost`, `*.local`, `*.internal`, `*.arpa` with
  `BlockedIPError`.
- Validate standard IP literals with `is_public_ip` (raising `BlockedIPError` if
  non-public).
- Parse POSIX `inet_aton` 1-to-4 part numeric IPv4 notations (decimal, `0x` hex,
  `0`-prefixed octal, shorthand `127.1`): if decoded IP is non-public raise
  `BlockedIPError`; otherwise reject non-canonical numeric IPv4 literal with
  `URLValidationError`.
- Strip `#fragment` and return `CanonicalURL`.

### `resolve_and_pin(url: str, *, resolver: Callable[[str, int], Iterable[str]] | None = None, allowed_schemes: Iterable[str] = ("https", "http"), allowed_ports: Iterable[int] | None = None) -> PinnedTarget`

- Canonicalizes `url`.
- If `host` is an IP literal, pins it directly; otherwise invokes `resolver(host, port)`
  once (default: `socket.getaddrinfo`).
- Requires at least one resolved IP and validates **every** resolved IP with
  `is_public_ip` (if any IP is non-public or invalid, raise `BlockedIPError`).
- Returns `PinnedTarget` with `pinned_ip` set to the first validated IP and
  `host_header` formatted as `host` (or `[host]` for IPv6) plus `:port` when
  non-default.

### `safe_fetch(url: str, *, transport: Callable[[PinnedTarget], HTTPResponse], resolver: Callable[[str, int], Iterable[str]] | None = None, max_redirects: int = 5, allowed_schemes: Iterable[str] = ("https", "http"), allowed_ports: Iterable[int] | None = None, allow_scheme_downgrade: bool = False) -> HTTPResponse`

- Validates and DNS-pins every hop via `resolve_and_pin` before calling
  `transport(pinned)`.
- On HTTP redirect status (`301`, `302`, `303`, `307`, `308`), extracts
  case-insensitive `Location` header, resolves relative targets via `urljoin`,
  enforces `max_redirects` (`TooManyRedirectsError`), blocks `https` -> `http`
  downgrade when `allow_scheme_downgrade=False` (`URLValidationError`), and
  re-validates + re-pins the redirect target.
