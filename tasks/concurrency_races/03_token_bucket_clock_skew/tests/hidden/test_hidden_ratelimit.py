"""Hidden tests for TOCTOU burst overshoot, float precision drift, and clock skew."""

import threading
import time
from decimal import Decimal

from ratelimit import QuotaPolicy, TenantRateLimiter


class FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t


def test_default_clock_is_monotonic():
    limiter = TenantRateLimiter(QuotaPolicy(capacity=5, refill_rate=1.0))
    assert limiter._clock is time.monotonic


def test_toctou_burst_overshoot_impossible_under_32_threads():
    clock = FakeClock(100.0)
    limiter = TenantRateLimiter(
        QuotaPolicy(capacity=20, refill_rate=10.0, window_limit=20, window_sec=10.0),
        clock=clock,
    )
    barrier = threading.Barrier(32)
    results: list[bool] = []
    res_lock = threading.Lock()

    def worker() -> None:
        barrier.wait(timeout=4.0)
        ok = limiter.allow("burst-tenant", cost=1)
        with res_lock:
            results.append(ok)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(32)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert not any(t.is_alive() for t in threads)
    assert results.count(True) == 20, f"Burst overshoot: {results.count(True)} allowed for cap=20"
    assert results.count(False) == 12
    st = limiter.stats("burst-tenant")
    assert (st.allowed, st.rejected, st.consumed_units) == (20, 12, 20)


def test_window_rejection_does_not_leak_bucket_tokens():
    clock = FakeClock(0.0)
    limiter = TenantRateLimiter(
        QuotaPolicy(capacity=10, refill_rate=0.0, window_limit=3, window_sec=5.0),
        clock=clock,
    )
    assert limiter.allow("t", cost=3) is True
    # Window is now full (3/3), while bucket still has 7 tokens.
    d_rej = limiter.check("t", cost=1)
    assert d_rej.allowed is False
    assert d_rej.remaining_tokens == 7.0
    assert d_rej.window_remaining == 0
    assert d_rej.retry_after == 5.0

    # Even after 10 rejected calls, bucket still must have 7 tokens when window resets.
    for _ in range(10):
        assert limiter.allow("t", cost=1) is False
    assert limiter.inspect("t").remaining_tokens == 7.0

    clock.t = 5.0
    assert limiter.allow("t", cost=3) is True
    assert limiter.inspect("t").remaining_tokens == 4.0


def test_zero_float_precision_drift_decimal_and_microsteps():
    clock = FakeClock(0.0)
    limiter = TenantRateLimiter(QuotaPolicy(capacity=10, refill_rate=10.0), clock=clock)
    # Drain all 10 tokens.
    assert limiter.allow("precise", cost=10) is True
    assert limiter.allow("precise", cost=1) is False

    # Classic IEEE-754 trap: 0.3 - 0.2 == 0.09999999999999998 (< 0.1).
    clock.t = 0.2
    assert limiter.allow("precise", cost=2) is True
    clock.t = 0.3
    assert limiter.allow("precise", cost=1) is True, "Float subtraction drift 0.3 - 0.2 missed token"

    # 10,000 tiny 0.0001s steps (= 1.0s total -> exact 10 tokens).
    assert limiter.allow("precise", cost=1) is False
    base = Decimal("0.3")
    step = Decimal("0.0001")
    for i in range(1, 10_001):
        clock.t = float(base + i * step)
        limiter.inspect("precise")

    d = limiter.check("precise", cost=10)
    assert d.allowed is True, f"Accumulated float drift prevented exact 10-token refill: {d}"
    assert d.remaining_tokens == 0.0


def test_backwards_clock_skew_never_corrupts_tokens_or_window():
    clock = FakeClock(100.0)
    limiter = TenantRateLimiter(
        QuotaPolicy(capacity=10, refill_rate=2.0, window_limit=5, window_sec=10.0),
        clock=clock,
    )
    assert limiter.allow("skew", cost=4) is True  # 6 tokens left, window_used=4

    # Clock jumps backwards by 50 seconds!
    clock.t = 50.0
    d1 = limiter.inspect("skew")
    assert d1.remaining_tokens == 6.0
    assert d1.window_remaining == 1

    # Consume final window unit during backwards skew.
    d2 = limiter.check("skew", cost=1)
    assert d2.allowed is True
    assert d2.remaining_tokens == 5.0
    assert d2.window_remaining == 0

    # Clock jumps forward to 105.0 (5s past high-water 100.0 -> +10 tokens capped at 10, window still active).
    clock.t = 105.0
    d3 = limiter.inspect("skew")
    assert d3.remaining_tokens == 10.0
    assert d3.window_remaining == 0

    # At 110.0, all 5 units from high-water 100.0 expire.
    clock.t = 110.0
    assert limiter.allow("skew", cost=5) is True


def test_parallel_multi_tenant_and_window_stress():
    clock = FakeClock(0.0)
    limiter = TenantRateLimiter(
        QuotaPolicy(capacity=50, refill_rate=0.0, window_limit=40, window_sec=10.0),
        clock=clock,
    )
    barrier = threading.Barrier(24)
    counts = {"A": 0, "B": 0, "C": 0}
    lock = threading.Lock()

    def worker(tid: int) -> None:
        tenant = ("A", "B", "C")[tid % 3]
        barrier.wait(timeout=4.0)
        ok_count = 0
        for _ in range(15):
            if limiter.allow(tenant, cost=1):
                ok_count += 1
        with lock:
            counts[tenant] += ok_count

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(24)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert not any(t.is_alive() for t in threads)
    assert counts == {"A": 40, "B": 40, "C": 40}
