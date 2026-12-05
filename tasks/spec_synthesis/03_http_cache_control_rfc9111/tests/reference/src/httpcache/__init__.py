"""httpcache: RFC 9111 HTTP cache freshness, Vary keying, and ETag validation engine."""

from .cache import (
    CacheDecision,
    CacheEntry,
    CacheMode,
    HttpCache,
    HttpRequest,
    HttpResponse,
    compare_etags,
    compute_age,
    compute_freshness_lifetime,
    evaluate_if_match,
    evaluate_if_none_match,
    evaluate_preconditions,
    parse_cache_control,
)

__all__ = [
    "CacheDecision",
    "CacheEntry",
    "CacheMode",
    "HttpCache",
    "HttpRequest",
    "HttpResponse",
    "compare_etags",
    "compute_age",
    "compute_freshness_lifetime",
    "evaluate_if_match",
    "evaluate_if_none_match",
    "evaluate_preconditions",
    "parse_cache_control",
]
