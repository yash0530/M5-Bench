"""Public smoke tests for httpcache."""

from httpcache import CacheMode, HttpCache, HttpRequest, HttpResponse


def test_smoke_hit_and_expiry():
    cache = HttpCache(mode=CacheMode.SHARED)
    req = HttpRequest("GET", "https://example.com/data")
    resp = HttpResponse(200, {"Cache-Control": "max-age=60", "ETag": '"v1"'}, b"hello")
    assert cache.store(req, resp, request_time=100.0, response_time=101.0)

    hit = cache.lookup(req, now=120.0)
    assert hit.action == "HIT"
    assert hit.response is not None
    assert hit.response.body == b"hello"

    stale = cache.lookup(req, now=200.0)
    assert stale.action == "REVALIDATE"
    assert stale.validation_headers.get("If-None-Match") == '"v1"'
