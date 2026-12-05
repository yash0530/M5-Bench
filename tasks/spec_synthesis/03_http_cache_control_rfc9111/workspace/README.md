# httpcache

RFC 9111 HTTP caching and RFC 9110 ETag conditional validation engine.

## Data Model

* `class CacheMode(StrEnum)`: `PRIVATE = "private"`, `SHARED = "shared"`
* `@dataclass(frozen=True) class HttpRequest`:
  * `method: str`
  * `url: str`
  * `headers: dict[str, str] = field(default_factory=dict)`
* `@dataclass(frozen=True) class HttpResponse`:
  * `status: int`
  * `headers: dict[str, str] = field(default_factory=dict)`
  * `body: bytes = b""`
* `@dataclass(frozen=True) class CacheEntry`:
  * `request_method: str`
  * `url: str`
  * `request_headers: dict[str, str]`
  * `response: HttpResponse`
  * `request_time: float`
  * `response_time: float`
  * `stored_at: float`
* `@dataclass(frozen=True) class CacheDecision`:
  * `action: str` — `"HIT"`, `"STALE_WHILE_REVALIDATE"`, `"REVALIDATE"`, or `"MISS"`
  * `response: HttpResponse | None = None`
  * `age: float | None = None`
  * `freshness_lifetime: float | None = None`
  * `needs_revalidation: bool = False`
  * `validation_headers: dict[str, str] = field(default_factory=dict)`
  * `matched_entry: CacheEntry | None = None`

## Functions

* `parse_cache_control(header_values: str | Sequence[str]) -> dict[str, str | None]`
  Parses one or more `Cache-Control` header strings into lowercased directive
  names mapped to unquoted string values (or `None` for flag directives).
  Commas inside double-quoted strings are preserved, not treated as separators.
* `compute_age(response_headers: Mapping[str, str], request_time: float, response_time: float, now: float) -> float`
  Exact RFC 9111 §4.2.3 age calculation:
  * `apparent_age = max(0.0, response_time - date_ts)` (`0.0` if no valid `Date`)
  * `response_delay = max(0.0, response_time - request_time)`
  * `corrected_age_value = age_hdr + response_delay` (`age_hdr` = non-neg int `Age` else `0.0`)
  * `initial_age = max(apparent_age, corrected_age_value)`
  * `resident_time = max(0.0, now - response_time)`
  * returns `initial_age + resident_time`
* `compute_freshness_lifetime(response_headers: Mapping[str, str], status: int, response_time: float, mode: CacheMode = CacheMode.SHARED) -> float | None`
  RFC 9111 §4.2.1 priority:
  1. In `CacheMode.SHARED`, valid non-neg int `s-maxage`
  2. Valid non-neg int `max-age`
  3. `Expires` header (`max(0.0, expires_ts - date_or_response_time)`, or `0.0` if invalid/non-date like `"0"`)
  4. Heuristic for `{200, 203, 204, 206, 300, 301, 404, 405, 410, 414, 501}` if `Last-Modified` is valid: `max(0.0, (date_or_response_time - last_modified_ts) * 0.10)`
  5. Otherwise `None`.
* `compare_etags(etag1: str, etag2: str, *, strong: bool = True) -> bool`
  RFC 9110 §8.8.3.2 comparison. Valid entity-tags have optional case-sensitive
  `W/` prefix followed by `"..."`. Strong comparison requires both tags to be
  strong (no `W/`) and identical opaque tags. Weak comparison ignores `W/`.
* `evaluate_if_match(header_value: str | None, current_etag: str | None) -> bool`
  RFC 9110 §13.1.1: `True` if header absent, or `current_etag is not None` and
  either `*` or any tag in the comma-separated header passes **strong** comparison.
* `evaluate_if_none_match(header_value: str | None, current_etag: str | None) -> bool`
  RFC 9110 §13.1.2: `True` (proceed) if header absent or `current_etag is None`
  or no tag matches `current_etag` via **weak** comparison (and not `*`).
* `evaluate_preconditions(method: str, request_headers: Mapping[str, str], current_etag: str | None) -> int | None`
  Returns `412` if `If-Match` fails; else if `If-None-Match` matches, returns
  `304` for `GET`/`HEAD` and `412` otherwise; else `None`.

## `HttpCache` Specification

* `HttpCache(mode: CacheMode = CacheMode.SHARED)`
* `store(request, response, *, request_time, response_time) -> bool`
  * Unsafe methods (`POST`, `PUT`, `DELETE`, `PATCH`): invalidate stored entries
    for `request.url` when `200 <= response.status < 400`, return `False`.
  * Only `GET`/`HEAD` responses are stored.
  * Rejects `no-store` (in request or response `Cache-Control`).
  * In `SHARED` mode, rejects `private` response directive, and rejects requests
    with `Authorization` unless response has `public`, `s-maxage`, or
    `must-revalidate`.
  * Requires heuristically cacheable status OR explicit freshness/cacheability
    (`max-age`, `s-maxage`, `Expires`, `public`).
  * Keys variants by `(method, url, vary_signature)` using normalized header
    values for every header named in `Vary`.
* `lookup(request, *, now) -> CacheDecision`
  * Non-`GET`/`HEAD` or request `no-store` -> `"MISS"`.
  * `Vary: *` entries never match -> `"MISS"`.
  * Request/response `no-cache` -> `"REVALIDATE"` with `If-None-Match` / `If-Modified-Since`.
  * Freshness check respects `current_age < freshness_lifetime`, request `max-age`,
    and request `min-fresh`. Fresh entries return `"HIT"` with updated `Age`
    header (`str(int(current_age))`).
  * Stale entries:
    * `must-revalidate` (or `proxy-revalidate` in `SHARED` mode) -> `"REVALIDATE"`.
    * `stale-while-revalidate=S` (when request does not specify `max-age`/`min-fresh`
      and `0 <= current_age - freshness_lifetime < S`) -> `"STALE_WHILE_REVALIDATE"`
      with updated `Age` header, `needs_revalidation=True`, and `validation_headers`.
    * Request `max-stale` (without `must-revalidate`) -> `"HIT"` if within limit.
    * Otherwise -> `"REVALIDATE"`.
* `apply_validation(request, validation_response, *, request_time, response_time) -> HttpResponse`
  Merges `304 Not Modified` headers onto the matching cached entry (preserving
  stored status & body), updates timestamps, re-stores, and returns the merged
  `HttpResponse`. For non-304 responses, stores if storable and returns
  `validation_response`.
