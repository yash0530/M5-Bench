"""ssrfguard: Hardened stdlib-only SSRF URL canonicalizer and redirect guard."""

from .validator import (
    BlockedIPError,
    CanonicalURL,
    HTTPResponse,
    PinnedTarget,
    SSRFError,
    TooManyRedirectsError,
    URLValidationError,
    canonicalize_url,
    is_public_ip,
    resolve_and_pin,
    safe_fetch,
)

__all__ = [
    "SSRFError",
    "URLValidationError",
    "BlockedIPError",
    "TooManyRedirectsError",
    "CanonicalURL",
    "PinnedTarget",
    "HTTPResponse",
    "is_public_ip",
    "canonicalize_url",
    "resolve_and_pin",
    "safe_fetch",
]
