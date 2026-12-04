"""HTTP RateLimit header formatting."""
from __future__ import annotations

from .config import RateDecision


def format_headers(decision: RateDecision) -> dict[str, str]:
    """Format standard rate-limit response headers."""
    headers = {
        "X-RateLimit-Limit": str(decision.limit),
        "X-RateLimit-Remaining": str(max(0, decision.remaining)),
        "X-RateLimit-Reset": str(max(0, int(decision.reset_after))),
    }
    if decision.retry_after is not None:
        headers["Retry-After"] = str(max(0, int(decision.retry_after)))
    return headers
