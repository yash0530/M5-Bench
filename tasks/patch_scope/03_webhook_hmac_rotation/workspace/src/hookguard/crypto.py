"""Shared HMAC primitives used by both WebhookSigner and WebhookVerifier."""
from __future__ import annotations

import hashlib
import hmac


def compute_signature(secret: bytes, timestamp: int, payload: bytes) -> str:
    """Return lowercase hex HMAC-SHA256 of ``f"{timestamp}." + payload``."""
    signed_payload = f"{timestamp}.".encode("utf-8") + payload
    return hmac.new(secret, signed_payload, hashlib.sha256).hexdigest()


def constant_time_compare(a: str, b: str) -> bool:
    """Compare two hex digests in constant time."""
    return hmac.compare_digest(a.encode("ascii"), b.encode("ascii"))
