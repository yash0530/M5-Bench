from ratelimit import LimiterConfig, TokenBucketLimiter, format_headers


class FakeClock:
    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def test_basic_burst_and_refill():
    clk = FakeClock(0.0)
    lim = TokenBucketLimiter(LimiterConfig(capacity=3, refill_rate=1.0), clock=clk)

    assert lim.allow("t1").remaining == 2
    assert lim.allow("t1").remaining == 1
    assert lim.allow("t1").remaining == 0

    denied = lim.allow("t1")
    assert denied.allowed is False
    assert denied.retry_after == 1.0

    clk.t = 1.0
    ok = lim.allow("t1")
    assert ok.allowed is True
    assert ok.remaining == 0


def test_format_headers_allowed():
    clk = FakeClock(0.0)
    lim = TokenBucketLimiter(LimiterConfig(capacity=2, refill_rate=1.0), clock=clk)
    d = lim.allow("u1")
    hdrs = format_headers(d)
    assert hdrs["X-RateLimit-Limit"] == "2"
    assert hdrs["X-RateLimit-Remaining"] == "1"
    assert hdrs["X-RateLimit-Reset"] == "1"
    assert "Retry-After" not in hdrs
