"""Hidden RFC 9111 & RFC 9110 tests for httpcache."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime

from httpcache import (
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


def _http_date(ts: float) -> str:
    return format_datetime(datetime.fromtimestamp(ts, tz=timezone.utc), usegmt=True)


def test_parse_cache_control_quoted_and_case_insensitive():
    cc = parse_cache_control([
        'No-Cache="Set-Cookie, X-Token", MAX-AGE=120',
        'stale-while-revalidate="30", Custom="a,b\\"c"',
    ])
    assert cc["no-cache"] == "Set-Cookie, X-Token"
    assert cc["max-age"] == "120"
    assert cc["stale-while-revalidate"] == "30"
    assert cc["custom"] == 'a,b"c'


def test_age_and_freshness_lifetime_rfc9111():
    t_req = 1_700_000_000.0
    t_resp = 1_700_000_004.0  # response_delay = 4
    date_ts = 1_699_999_994.0  # apparent_age = 10
    headers = {
        "Date": _http_date(date_ts),
        "Age": "3",  # corrected_age_value = 3 + 4 = 7; initial_age = max(10, 7) = 10
        "Cache-Control": "max-age=60, s-maxage=25",
    }
    age = compute_age(headers, request_time=t_req, response_time=t_resp, now=t_resp + 12.0)
    assert age == 22.0  # 10 + 12

    assert compute_freshness_lifetime(headers, 200, t_resp, CacheMode.SHARED) == 25.0
    assert compute_freshness_lifetime(headers, 200, t_resp, CacheMode.PRIVATE) == 60.0

    # Expires fallback and invalid Expires -> 0.0
    exp_headers = {"Date": _http_date(t_resp), "Expires": _http_date(t_resp + 45.0)}
    assert compute_freshness_lifetime(exp_headers, 200, t_resp, CacheMode.SHARED) == 45.0
    assert compute_freshness_lifetime({"Expires": "0"}, 200, t_resp, CacheMode.SHARED) == 0.0

    # 10% Last-Modified heuristic
    heur_headers = {"Date": _http_date(t_resp), "Last-Modified": _http_date(t_resp - 1000.0)}
    assert compute_freshness_lifetime(heur_headers, 200, t_resp, CacheMode.SHARED) == 100.0
    assert compute_freshness_lifetime(heur_headers, 500, t_resp, CacheMode.SHARED) is None


def test_no_store_private_authorization_and_must_revalidate():
    shared = HttpCache(mode=CacheMode.SHARED)
    priv = HttpCache(mode=CacheMode.PRIVATE)

    # no-store in response or request prevents storage
    req = HttpRequest("GET", "https://ex.com/secret")
    assert not shared.store(req, HttpResponse(200, {"Cache-Control": "no-store, max-age=60"}, b"x"), request_time=0.0, response_time=0.0)
    assert not shared.store(HttpRequest("GET", "https://ex.com/secret2", {"Cache-Control": "no-store"}), HttpResponse(200, {"Cache-Control": "max-age=60"}, b"x"), request_time=0.0, response_time=0.0)

    # private rejected in shared, allowed in private
    priv_resp = HttpResponse(200, {"Cache-Control": "private, max-age=30"}, b"user")
    assert not shared.store(req, priv_resp, request_time=0.0, response_time=0.0)
    assert priv.store(req, priv_resp, request_time=0.0, response_time=0.0)
    assert priv.lookup(req, now=10.0).action == "HIT"

    # Authorization in shared cache requires public / s-maxage / must-revalidate
    auth_req = HttpRequest("GET", "https://ex.com/auth", {"Authorization": "Bearer tok"})
    assert not shared.store(auth_req, HttpResponse(200, {"Cache-Control": "max-age=60"}, b"nope"), request_time=0.0, response_time=0.0)
    assert shared.store(auth_req, HttpResponse(200, {"Cache-Control": "public, max-age=60"}, b"ok"), request_time=0.0, response_time=0.0)

    # must-revalidate overrides stale-while-revalidate and max-stale
    mr_req = HttpRequest("GET", "https://ex.com/mr")
    shared.store(
        mr_req,
        HttpResponse(200, {"Cache-Control": "max-age=10, must-revalidate, stale-while-revalidate=30", "ETag": '"m1"'}, b"mr"),
        request_time=100.0,
        response_time=100.0,
    )
    stale_req = HttpRequest("GET", "https://ex.com/mr", {"Cache-Control": "max-stale=50"})
    dec = shared.lookup(stale_req, now=115.0)
    assert dec.action == "REVALIDATE"
    assert dec.validation_headers == {"If-None-Match": '"m1"'}


def test_no_cache_swr_age_header_and_304_validation():
    cache = HttpCache(mode=CacheMode.SHARED)
    req = HttpRequest("GET", "https://ex.com/doc")
    cache.store(
        req,
        HttpResponse(200, {"Cache-Control": "no-cache, max-age=100", "ETag": '"e1"'}, b"v1"),
        request_time=10.0,
        response_time=10.0,
    )
    # Response no-cache forces REVALIDATE even when age < max-age
    d1 = cache.lookup(req, now=15.0)
    assert d1.action == "REVALIDATE"
    assert d1.validation_headers == {"If-None-Match": '"e1"'}

    # Apply 304 updating headers and refreshing freshness
    merged = cache.apply_validation(
        req,
        HttpResponse(304, {"Cache-Control": "max-age=20, stale-while-revalidate=15", "ETag": '"e2"'}),
        request_time=20.0,
        response_time=20.0,
    )
    assert merged.status == 200 and merged.body == b"v1"

    hit = cache.lookup(req, now=32.0)
    assert hit.action == "HIT"
    assert hit.response is not None and hit.response.headers["Age"] == "12"

    swr = cache.lookup(req, now=45.0)
    assert swr.action == "STALE_WHILE_REVALIDATE"
    assert swr.needs_revalidation is True
    assert swr.response is not None and swr.response.headers["Age"] == "25"
    assert swr.validation_headers == {"If-None-Match": '"e2"'}


def test_vary_keying_vary_star_and_unsafe_invalidation():
    cache = HttpCache(mode=CacheMode.SHARED)
    url = "https://ex.com/items"
    r1 = HttpRequest("GET", url, {"Accept-Encoding": "gzip", "X-Unused": "1"})
    r2 = HttpRequest("GET", url, {"Accept-Encoding": "br", "X-Unused": "2"})
    r3 = HttpRequest("GET", url, {"Accept-Encoding": "  gzip  "})

    cache.store(
        r1,
        HttpResponse(200, {"Cache-Control": "max-age=60", "Vary": "Accept-Encoding"}, b"GZIP"),
        request_time=0.0,
        response_time=0.0,
    )
    cache.store(
        r2,
        HttpResponse(200, {"Cache-Control": "max-age=60", "Vary": "Accept-Encoding"}, b"BR"),
        request_time=0.0,
        response_time=0.0,
    )
    assert cache.lookup(r3, now=5.0).response.body == b"GZIP"
    assert cache.lookup(r2, now=5.0).response.body == b"BR"
    assert cache.lookup(HttpRequest("GET", url), now=5.0).action == "MISS"

    # Unsafe POST invalidates stored variants for url on 2xx/3xx
    assert not cache.store(HttpRequest("POST", url), HttpResponse(204, {}), request_time=6.0, response_time=6.0)
    assert cache.lookup(r1, now=7.0).action == "MISS"
    assert cache.lookup(r2, now=7.0).action == "MISS"

    # Vary: * never hits
    star_req = HttpRequest("GET", "https://ex.com/star", {"Accept": "application/json"})
    cache.store(
        star_req,
        HttpResponse(200, {"Cache-Control": "max-age=60", "Vary": "*"}, b"uncacheable_vary"),
        request_time=0.0,
        response_time=0.0,
    )
    assert cache.lookup(star_req, now=1.0).action == "MISS"


def test_weak_strong_etag_preconditions():
    assert compare_etags('"a"', '"a"', strong=True)
    assert not compare_etags('W/"a"', '"a"', strong=True)
    assert not compare_etags('W/"a"', 'W/"a"', strong=True)
    assert compare_etags('W/"a"', '"a"', strong=False)
    assert compare_etags('W/"a"', 'W/"a"', strong=False)
    assert not compare_etags('w/"a"', 'w/"a"', strong=False)  # W/ is case-sensitive

    assert evaluate_if_match('"x", "y,z"', '"y,z"')
    assert not evaluate_if_match('W/"x"', 'W/"x"')
    assert evaluate_if_match("*", '"x"')
    assert not evaluate_if_match("*", None)

    assert not evaluate_if_none_match('"a", W/"b"', '"b"')
    assert evaluate_if_none_match('"a"', '"b"')
    assert evaluate_if_none_match("*", None)
    assert not evaluate_if_none_match("*", '"x"')

    assert evaluate_preconditions("GET", {"If-None-Match": 'W/"1"'}, '"1"') == 304
    assert evaluate_preconditions("HEAD", {"If-None-Match": 'W/"1"'}, '"1"') == 304
    assert evaluate_preconditions("PUT", {"If-None-Match": 'W/"1"'}, '"1"') == 412
    assert evaluate_preconditions("DELETE", {"If-Match": 'W/"1"'}, '"1"') == 412
    assert evaluate_preconditions("PUT", {"If-Match": '"1"'}, '"1"') is None
