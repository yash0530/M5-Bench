#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/httpcache/cache.py <<'PYEOF'
"""RFC 9111 HTTP caching and RFC 9110 ETag conditional validation engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timezone
from email.utils import parsedate_to_datetime
from enum import StrEnum
from typing import Mapping, Sequence


class CacheMode(StrEnum):
    PRIVATE = "private"
    SHARED = "shared"


@dataclass(frozen=True)
class HttpRequest:
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""


@dataclass(frozen=True)
class CacheEntry:
    request_method: str
    url: str
    request_headers: dict[str, str]
    response: HttpResponse
    request_time: float
    response_time: float
    stored_at: float


@dataclass(frozen=True)
class CacheDecision:
    action: str
    response: HttpResponse | None = None
    age: float | None = None
    freshness_lifetime: float | None = None
    needs_revalidation: bool = False
    validation_headers: dict[str, str] = field(default_factory=dict)
    matched_entry: CacheEntry | None = None


_HEURISTIC_STATUSES = frozenset({200, 203, 204, 206, 300, 301, 404, 405, 410, 414, 501})
_UNSAFE_METHODS = frozenset({"POST", "PUT", "DELETE", "PATCH"})


def _get_header(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    vals = [v for k, v in headers.items() if k.lower() == target]
    if not vals:
        return None
    return ", ".join(vals)


def _split_quoted_commas(raw: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    in_quotes = False
    escaped = False
    for ch in raw:
        if escaped:
            cur.append(ch)
            escaped = False
            continue
        if in_quotes and ch == "\\":
            cur.append(ch)
            escaped = True
            continue
        if ch == '"':
            in_quotes = not in_quotes
            cur.append(ch)
            continue
        if ch == "," and not in_quotes:
            item = "".join(cur).strip()
            if item:
                parts.append(item)
            cur.clear()
            continue
        cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _unquote(val: str) -> str:
    v = val.strip()
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        inner = v[1:-1]
        out: list[str] = []
        esc = False
        for ch in inner:
            if esc:
                out.append(ch)
                esc = False
            elif ch == "\\":
                esc = True
            else:
                out.append(ch)
        return "".join(out)
    return v


def parse_cache_control(header_values: str | Sequence[str]) -> dict[str, str | None]:
    if isinstance(header_values, str):
        values = [header_values]
    else:
        values = list(header_values)

    directives: dict[str, str | None] = {}
    for raw in values:
        for item in _split_quoted_commas(raw):
            if "=" in item:
                name, val = item.split("=", 1)
                dname = name.strip().lower()
                if dname:
                    directives[dname] = _unquote(val)
            else:
                dname = item.strip().lower()
                if dname:
                    directives[dname] = None
    return directives


def _parse_nonneg_int(val: str | None) -> int | None:
    if val is None:
        return None
    s = val.strip()
    if not s.isdigit():
        return None
    return int(s)


def _parse_http_date(raw: str | None) -> float | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    try:
        dt = parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def compute_age(
    response_headers: Mapping[str, str],
    request_time: float,
    response_time: float,
    now: float,
) -> float:
    date_ts = _parse_http_date(_get_header(response_headers, "Date"))
    apparent_age = max(0.0, response_time - date_ts) if date_ts is not None else 0.0
    response_delay = max(0.0, response_time - request_time)

    age_raw = _get_header(response_headers, "Age")
    age_int = _parse_nonneg_int(age_raw)
    age_value = float(age_int) if age_int is not None else 0.0

    corrected_age_value = age_value + response_delay
    initial_age = max(apparent_age, corrected_age_value)
    resident_time = max(0.0, now - response_time)
    return initial_age + resident_time


def compute_freshness_lifetime(
    response_headers: Mapping[str, str],
    status: int,
    response_time: float,
    mode: CacheMode = CacheMode.SHARED,
) -> float | None:
    cc_raw = _get_header(response_headers, "Cache-Control")
    cc = parse_cache_control(cc_raw) if cc_raw else {}

    if mode == CacheMode.SHARED and "s-maxage" in cc:
        s_max = _parse_nonneg_int(cc["s-maxage"])
        if s_max is not None:
            return float(s_max)

    if "max-age" in cc:
        max_age = _parse_nonneg_int(cc["max-age"])
        if max_age is not None:
            return float(max_age)

    date_ts = _parse_http_date(_get_header(response_headers, "Date"))
    date_base = date_ts if date_ts is not None else response_time

    expires_raw = _get_header(response_headers, "Expires")
    if expires_raw is not None:
        expires_ts = _parse_http_date(expires_raw)
        if expires_ts is None:
            return 0.0
        return max(0.0, expires_ts - date_base)

    if status in _HEURISTIC_STATUSES:
        last_mod_ts = _parse_http_date(_get_header(response_headers, "Last-Modified"))
        if last_mod_ts is not None:
            return max(0.0, (date_base - last_mod_ts) * 0.10)

    return None


def _parse_etag(raw: str) -> tuple[bool, str] | None:
    s = raw.strip()
    weak = False
    if s.startswith("W/"):
        weak = True
        s = s[2:]
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return weak, s[1:-1]
    return None


def compare_etags(etag1: str, etag2: str, *, strong: bool = True) -> bool:
    p1 = _parse_etag(etag1)
    p2 = _parse_etag(etag2)
    if p1 is None or p2 is None:
        return False
    w1, tag1 = p1
    w2, tag2 = p2
    if strong and (w1 or w2):
        return False
    return tag1 == tag2


def evaluate_if_match(header_value: str | None, current_etag: str | None) -> bool:
    if header_value is None:
        return True
    if current_etag is None:
        return False
    if header_value.strip() == "*":
        return True
    return any(compare_etags(tok, current_etag, strong=True) for tok in _split_quoted_commas(header_value))


def evaluate_if_none_match(header_value: str | None, current_etag: str | None) -> bool:
    if header_value is None:
        return True
    if current_etag is None:
        return True
    if header_value.strip() == "*":
        return False
    return not any(compare_etags(tok, current_etag, strong=False) for tok in _split_quoted_commas(header_value))


def evaluate_preconditions(
    method: str,
    request_headers: Mapping[str, str],
    current_etag: str | None,
) -> int | None:
    if_match = _get_header(request_headers, "If-Match")
    if not evaluate_if_match(if_match, current_etag):
        return 412
    if_none_match = _get_header(request_headers, "If-None-Match")
    if not evaluate_if_none_match(if_none_match, current_etag):
        return 304 if method.upper() in ("GET", "HEAD") else 412
    return None


def _norm_header_value(val: str | None) -> str | None:
    if val is None:
        return None
    return " ".join(val.split())


def _parse_vary_fields(headers: Mapping[str, str]) -> tuple[bool, tuple[str, ...]]:
    vary_raw = _get_header(headers, "Vary")
    if not vary_raw:
        return False, ()
    fields = [f.strip().lower() for f in vary_raw.split(",") if f.strip()]
    if "*" in fields:
        return True, ("*",)
    return False, tuple(sorted(set(fields)))


def _vary_signature(request_headers: Mapping[str, str], vary_fields: tuple[str, ...]) -> tuple[tuple[str, str | None], ...]:
    return tuple((f, _norm_header_value(_get_header(request_headers, f))) for f in vary_fields)


def _with_age_header(response: HttpResponse, age_sec: float) -> HttpResponse:
    headers = {k: v for k, v in response.headers.items() if k.lower() != "age"}
    headers["Age"] = str(int(max(0.0, age_sec)))
    return HttpResponse(status=response.status, headers=headers, body=response.body)


def _validation_headers_for(entry: CacheEntry) -> dict[str, str]:
    out: dict[str, str] = {}
    etag = _get_header(entry.response.headers, "ETag")
    if etag is not None:
        out["If-None-Match"] = etag
    last_mod = _get_header(entry.response.headers, "Last-Modified")
    if last_mod is not None:
        out["If-Modified-Since"] = last_mod
    return out


class HttpCache:
    """RFC 9111 HTTP cache state machine."""

    def __init__(self, mode: CacheMode = CacheMode.SHARED) -> None:
        self.mode = mode
        self._entries: dict[
            tuple[str, str],
            dict[tuple[tuple[str, str | None], ...], tuple[bool, tuple[str, ...], CacheEntry]],
        ] = {}

    def _invalidate_url(self, url: str) -> None:
        for m in ("GET", "HEAD"):
            self._entries.pop((m, url), None)

    def store(
        self,
        request: HttpRequest,
        response: HttpResponse,
        *,
        request_time: float,
        response_time: float,
    ) -> bool:
        method = request.method.upper()
        if method in _UNSAFE_METHODS:
            if 200 <= response.status < 400:
                self._invalidate_url(request.url)
            return False

        if method not in ("GET", "HEAD"):
            return False

        req_cc = parse_cache_control(_get_header(request.headers, "Cache-Control") or "")
        resp_cc = parse_cache_control(_get_header(response.headers, "Cache-Control") or "")

        if "no-store" in req_cc or "no-store" in resp_cc:
            return False

        if self.mode == CacheMode.SHARED and "private" in resp_cc:
            return False

        if self.mode == CacheMode.SHARED and _get_header(request.headers, "Authorization") is not None:
            if not any(d in resp_cc for d in ("public", "s-maxage", "must-revalidate")):
                return False

        has_explicit = (
            "max-age" in resp_cc
            or (self.mode == CacheMode.SHARED and "s-maxage" in resp_cc)
            or "public" in resp_cc
            or _get_header(response.headers, "Expires") is not None
        )
        if response.status not in _HEURISTIC_STATUSES and not has_explicit:
            return False

        vary_star, vary_fields = _parse_vary_fields(response.headers)
        sig = _vary_signature(request.headers, vary_fields)
        captured_req_headers = {f: norm for f, norm in sig if norm is not None}
        entry = CacheEntry(
            request_method=method,
            url=request.url,
            request_headers=captured_req_headers,
            response=response,
            request_time=request_time,
            response_time=response_time,
            stored_at=response_time,
        )
        bucket = self._entries.setdefault((method, request.url), {})
        bucket[sig] = (vary_star, vary_fields, entry)
        return True

    def _find_matching_entry(self, request: HttpRequest) -> CacheEntry | None:
        method = request.method.upper()
        bucket = self._entries.get((method, request.url))
        if not bucket:
            return None
        matches: list[CacheEntry] = []
        for vary_star, vary_fields, entry in bucket.values():
            if vary_star:
                continue
            if all(
                _norm_header_value(_get_header(request.headers, f))
                == _norm_header_value(entry.request_headers.get(f))
                for f in vary_fields
            ):
                matches.append(entry)
        if not matches:
            return None
        return max(matches, key=lambda e: e.stored_at)

    def lookup(self, request: HttpRequest, *, now: float) -> CacheDecision:
        method = request.method.upper()
        if method not in ("GET", "HEAD"):
            return CacheDecision(action="MISS")

        req_cc = parse_cache_control(_get_header(request.headers, "Cache-Control") or "")
        if "no-store" in req_cc:
            return CacheDecision(action="MISS")

        entry = self._find_matching_entry(request)
        if entry is None:
            return CacheDecision(action="MISS")

        resp_cc = parse_cache_control(_get_header(entry.response.headers, "Cache-Control") or "")
        age = compute_age(entry.response.headers, entry.request_time, entry.response_time, now)
        freshness = compute_freshness_lifetime(
            entry.response.headers,
            entry.response.status,
            entry.response_time,
            self.mode,
        )
        val_headers = _validation_headers_for(entry)

        if "no-cache" in req_cc or "no-cache" in resp_cc:
            return CacheDecision(
                action="REVALIDATE",
                age=age,
                freshness_lifetime=freshness,
                needs_revalidation=True,
                validation_headers=val_headers,
                matched_entry=entry,
            )

        is_fresh = freshness is not None and age < freshness
        req_max_age = _parse_nonneg_int(req_cc.get("max-age")) if "max-age" in req_cc else None
        if req_max_age is not None:
            is_fresh = is_fresh and (age < req_max_age)
        req_min_fresh = _parse_nonneg_int(req_cc.get("min-fresh")) if "min-fresh" in req_cc else None
        if req_min_fresh is not None:
            is_fresh = is_fresh and (freshness is not None) and ((freshness - age) >= req_min_fresh)

        if is_fresh:
            return CacheDecision(
                action="HIT",
                response=_with_age_header(entry.response, age),
                age=age,
                freshness_lifetime=freshness,
                needs_revalidation=False,
                validation_headers={},
                matched_entry=entry,
            )

        must_reval = ("must-revalidate" in resp_cc) or (
            self.mode == CacheMode.SHARED and "proxy-revalidate" in resp_cc
        )
        if must_reval:
            return CacheDecision(
                action="REVALIDATE",
                age=age,
                freshness_lifetime=freshness,
                needs_revalidation=True,
                validation_headers=val_headers,
                matched_entry=entry,
            )

        if "stale-while-revalidate" in resp_cc and req_max_age is None and req_min_fresh is None:
            swr = _parse_nonneg_int(resp_cc.get("stale-while-revalidate"))
            if swr is not None and freshness is not None and 0.0 <= (age - freshness) < swr:
                return CacheDecision(
                    action="STALE_WHILE_REVALIDATE",
                    response=_with_age_header(entry.response, age),
                    age=age,
                    freshness_lifetime=freshness,
                    needs_revalidation=True,
                    validation_headers=val_headers,
                    matched_entry=entry,
                )

        if "max-stale" in req_cc and freshness is not None:
            raw_ms = req_cc["max-stale"]
            if raw_ms is None:
                return CacheDecision(
                    action="HIT",
                    response=_with_age_header(entry.response, age),
                    age=age,
                    freshness_lifetime=freshness,
                    needs_revalidation=False,
                    validation_headers={},
                    matched_entry=entry,
                )
            ms_int = _parse_nonneg_int(raw_ms)
            if ms_int is not None and (age - freshness) <= ms_int:
                return CacheDecision(
                    action="HIT",
                    response=_with_age_header(entry.response, age),
                    age=age,
                    freshness_lifetime=freshness,
                    needs_revalidation=False,
                    validation_headers={},
                    matched_entry=entry,
                )

        return CacheDecision(
            action="REVALIDATE",
            age=age,
            freshness_lifetime=freshness,
            needs_revalidation=True,
            validation_headers=val_headers,
            matched_entry=entry,
        )

    def apply_validation(
        self,
        request: HttpRequest,
        validation_response: HttpResponse,
        *,
        request_time: float,
        response_time: float,
    ) -> HttpResponse:
        if validation_response.status == 304:
            entry = self._find_matching_entry(request)
            if entry is not None:
                merged_headers = dict(entry.response.headers)
                for new_k, new_v in validation_response.headers.items():
                    for existing_k in [k for k in merged_headers if k.lower() == new_k.lower()]:
                        del merged_headers[existing_k]
                    merged_headers[new_k] = new_v
                if _get_header(validation_response.headers, "Age") is None:
                    for k in [k for k in merged_headers if k.lower() == "age"]:
                        del merged_headers[k]
                merged_resp = HttpResponse(
                    status=entry.response.status,
                    headers=merged_headers,
                    body=entry.response.body,
                )
                self.store(
                    request,
                    merged_resp,
                    request_time=request_time,
                    response_time=response_time,
                )
                return merged_resp
        self.store(
            request,
            validation_response,
            request_time=request_time,
            response_time=response_time,
        )
        return validation_response
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for RFC 9111 s-maxage, stale-while-revalidate, Vary, and ETags."""

from httpcache import (
    CacheMode,
    HttpCache,
    HttpRequest,
    HttpResponse,
    compare_etags,
    evaluate_preconditions,
)


def test_s_maxage_must_revalidate_and_stale_while_revalidate():
    cache = HttpCache(mode=CacheMode.SHARED)
    req = HttpRequest("GET", "https://api.example.com/feed")
    resp = HttpResponse(
        200,
        {"Cache-Control": "max-age=60, s-maxage=10, stale-while-revalidate=20"},
        b"payload",
    )
    assert cache.store(req, resp, request_time=100.0, response_time=100.0)
    assert cache.lookup(req, now=105.0).action == "HIT"
    swr = cache.lookup(req, now=115.0)
    assert swr.action == "STALE_WHILE_REVALIDATE"
    assert swr.needs_revalidation is True
    assert cache.lookup(req, now=135.0).action == "REVALIDATE"


def test_vary_and_weak_strong_etags():
    cache = HttpCache(mode=CacheMode.SHARED)
    r_gz = HttpRequest("GET", "https://cdn.example.com/a", {"Accept-Encoding": "gzip"})
    r_br = HttpRequest("GET", "https://cdn.example.com/a", {"Accept-Encoding": "br"})
    cache.store(
        r_gz,
        HttpResponse(200, {"Cache-Control": "max-age=60", "Vary": "Accept-Encoding"}, b"gz"),
        request_time=0.0,
        response_time=0.0,
    )
    cache.store(
        r_br,
        HttpResponse(200, {"Cache-Control": "max-age=60", "Vary": "Accept-Encoding"}, b"br"),
        request_time=0.0,
        response_time=0.0,
    )
    assert cache.lookup(r_gz, now=10.0).response.body == b"gz"
    assert cache.lookup(r_br, now=10.0).response.body == b"br"

    assert not compare_etags('W/"abc"', 'W/"abc"', strong=True)
    assert compare_etags('W/"abc"', '"abc"', strong=False)
    assert evaluate_preconditions("GET", {"If-None-Match": 'W/"abc"'}, '"abc"') == 304
    assert evaluate_preconditions("PUT", {"If-Match": 'W/"abc"'}, '"abc"') == 412
PYEOF
