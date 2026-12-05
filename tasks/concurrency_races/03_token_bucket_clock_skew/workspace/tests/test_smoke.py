"""Public smoke tests for ratelimit (single-threaded integer steps)."""

from ratelimit import QuotaPolicy, TenantRateLimiter


class StepClock:
    def __init__(self, start: float = 0.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t


def test_basic_bucket_and_refill():
    clock = StepClock(0.0)
    limiter = TenantRateLimiter(QuotaPolicy(capacity=3, refill_rate=1.0), clock=clock)

    assert limiter.allow("t1") is True
    assert limiter.allow("t1") is True
    assert limiter.allow("t1") is True
    assert limiter.allow("t1") is False

    clock.t = 2.0
    assert limiter.allow("t1", cost=2) is True
    assert limiter.allow("t1") is False

    st = limiter.stats("t1")
    assert st.allowed == 4
    assert st.rejected == 2
    assert st.consumed_units == 5


def test_basic_sliding_window():
    clock = StepClock(10.0)
    limiter = TenantRateLimiter(
        QuotaPolicy(capacity=10, refill_rate=10.0, window_limit=3, window_sec=5.0),
        clock=clock,
    )
    assert limiter.allow("t2", 2) is True
    assert limiter.allow("t2", 1) is True
    assert limiter.allow("t2", 1) is False

    clock.t = 15.0
    assert limiter.allow("t2", 1) is True
