# httpcache — RFC 9111 HTTP Cache Freshness, Vary & Validation Engine

You are working in the `httpcache` repository (current directory), a greenfield
RFC 9111 HTTP caching and RFC 9110 conditional ETag validation engine.

## Task

Read `README.md` for the complete specification of `CacheMode`, `HttpRequest`,
`HttpResponse`, `CacheEntry`, `CacheDecision`, `HttpCache`, `parse_cache_control`,
`compute_age`, `compute_freshness_lifetime`, `compare_etags`,
`evaluate_if_match`, `evaluate_if_none_match`, and `evaluate_preconditions`.

Currently `src/httpcache/cache.py` contains only typed stubs raising
`NotImplementedError`. Implement the full engine in Python 3.12 stdlib only,
paying careful attention to:

1. **Cache-Control parsing & directives**: quoted-string handling, `max-age`,
   `s-maxage` (shared cache priority), `no-cache`, `no-store`, `private`,
   `public`, `must-revalidate`, `proxy-revalidate`, `stale-while-revalidate`,
   `min-fresh`, and `max-stale`.
2. **RFC 9111 `Age` & Freshness Lifetime**: `apparent_age`, `response_delay`,
   `corrected_age_value`, `initial_age`, `resident_time`, `Expires` fallback, and
   10% `Last-Modified` heuristic freshness.
3. **`Vary` keying & unsafe invalidation**: multi-variant keying by `Vary`
   header fields, `Vary: *` never matching, and unsafe methods (`POST`, `PUT`,
   `DELETE`, `PATCH`) invalidating stored URL entries on 2xx/3xx responses.
4. **Weak/Strong `ETag` & Preconditions**: `compare_etags`, `If-Match` (strong
   comparison, 412), `If-None-Match` (weak comparison, 304 on `GET`/`HEAD`,
   412 on unsafe methods), and `304 Not Modified` header merging via
   `apply_validation`.

## What to do

1. Implement `src/httpcache/cache.py` (using Python 3.12 stdlib only).
2. Add a regression test file under `tests/` (e.g., `tests/test_regression.py`)
   that **fails on the initial skeleton** and **passes with your implementation**,
   exercising the public `httpcache` API only.

## Constraints

- Do not modify `pyproject.toml`, `README.md`, or `tests/test_smoke.py`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
