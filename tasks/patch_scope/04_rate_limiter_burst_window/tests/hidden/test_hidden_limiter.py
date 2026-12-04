"""Hidden contract tests for RL-504 (never shipped to the agent)."""
from __future__ import annotations

import inspect
import threading

import pytest

from ratelimit import LimiterConfig, RateDecision, TokenBucketLimiter, format_headers


class ManualClock:
    def __init__(self, t: float = 10.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def test_allow_signature_contract():
    params = inspect.signature(TokenBucketLimiter.allow).parameters
    assert list(params) == ["self", "key", "cost", "dry_run"]
    assert params["key"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert params["cost"].kind is inspect.Parameter.KEYWORD_ONLY and params["cost"].default == 1
    assert params["dry_run"].kind is inspect.Parameter.KEYWORD_ONLY and params["dry_run"].default is False


@pytest.mark.parametrize("bad_cost", [0, -1, True, False, 1.5])
def test_invalid_cost_rejected(bad_cost):
    lim = TokenBucketLimiter(LimiterConfig(capacity=5, refill_rate=1.0), clock=ManualClock())
    with pytest.raises(ValueError):
        lim.allow("k", cost=bad_cost)


def test_cost_exceeding_capacity_rejected_without_mutating_bucket():
    clk = ManualClock(0.0)
    lim = TokenBucketLimiter(LimiterConfig(capacity=5, refill_rate=1.0), clock=clk)
    assert lim.allow("k", cost=2).remaining == 3
    with pytest.raises(ValueError):
        lim.allow("k", cost=6)
    assert lim.allow("k", dry_run=True).remaining == 3


def test_atomic_multi_token_cost_and_no_partial_drain():
    clk = ManualClock(0.0)
    lim = TokenBucketLimiter(LimiterConfig(capacity=10, refill_rate=2.0), clock=clk)

    d1 = lim.allow("tenant", cost=7)
    assert d1.allowed is True and d1.remaining == 3
    assert d1.reset_after == pytest.approx(3.5)

    # 3 tokens left < cost=4 -> must deny and NOT drain the 3 tokens
    d2 = lim.allow("tenant", cost=4)
    assert d2.allowed is False
    assert d2.remaining == 3
    assert d2.retry_after == pytest.approx(0.5)

    # Advance 0.5s -> +1 token => 4 tokens -> succeeds with 0 left
    clk.t = 0.5
    d3 = lim.allow("tenant", cost=4)
    assert d3.allowed is True
    assert d3.remaining == 0


def test_dry_run_does_not_create_or_mutate_bucket():
    clk = ManualClock(0.0)
    lim = TokenBucketLimiter(LimiterConfig(capacity=4, refill_rate=1.0), clock=clk)

    # Unseen key: dry_run must NOT create bucket or freeze last_refill
    peek1 = lim.allow("ghost", cost=2, dry_run=True)
    assert peek1.allowed is True and peek1.remaining == 4 and peek1.reset_after == 0.0
    assert "ghost" not in lim._buckets

    # Mutate real bucket, then dry_run
    lim.allow("real", cost=3)
    clk.t = 0.5  # +0.5 -> 1.5 tokens
    peek2 = lim.allow("real", cost=2, dry_run=True)
    assert peek2.allowed is False and peek2.remaining == 1 and peek2.retry_after == pytest.approx(0.5)
    # Subsequent real call at t=1.0 still sees full 1.0s refill from t=0.0 -> 2.0 tokens
    clk.t = 1.0
    assert lim.allow("real", cost=2).allowed is True


def test_overrides_and_clearing_preserve_and_clamp_tokens():
    clk = ManualClock(0.0)
    lim = TokenBucketLimiter(LimiterConfig(capacity=4, refill_rate=1.0), clock=clk)

    # Default capacity=4; override up to capacity=10, rate=2.0
    lim.set_override("vip", capacity=10, refill_rate=2.0)
    assert lim.allow("vip", cost=8).remaining == 2
    clk.t = 1.0  # +2 tokens -> 4 tokens
    assert lim.allow("vip", dry_run=True).remaining == 4

    # Shrink override capacity to 3 -> existing 4 tokens clamped to 3
    lim.set_override("vip", capacity=3, refill_rate=1.0)
    assert lim.allow("vip", dry_run=True).remaining == 3

    # Clear override back to default (capacity=4, rate=1.0)
    assert lim.clear_override("vip") is True
    assert lim.clear_override("vip") is False
    assert lim.allow("vip", cost=3).remaining == 0
    with pytest.raises(ValueError):
        lim.allow("vip", cost=5)


@pytest.mark.parametrize("cap,rate", [(0, 1.0), (True, 1.0), (5, 0), (5, -1), (5, True), (5, float("nan")), (5, float("inf"))])
def test_override_validation(cap, rate):
    lim = TokenBucketLimiter(LimiterConfig(capacity=5, refill_rate=1.0))
    with pytest.raises(ValueError):
        lim.set_override("k", capacity=cap, refill_rate=rate)


def test_format_headers_ceiling_and_retry_after_presence():
    allowed_dec = RateDecision(allowed=True, limit=10, remaining=7, reset_after=0.2, retry_after=None)
    assert format_headers(allowed_dec) == {
        "X-RateLimit-Limit": "10",
        "X-RateLimit-Remaining": "7",
        "X-RateLimit-Reset": "1",
    }

    # Even if a caller passes retry_after=0.0 on an allowed decision, Retry-After must be omitted
    allowed_with_zero = RateDecision(allowed=True, limit=10, remaining=10, reset_after=0.0, retry_after=0.0)
    assert "Retry-After" not in format_headers(allowed_with_zero)

    denied_dec = RateDecision(allowed=False, limit=10, remaining=0, reset_after=9.1, retry_after=0.25)
    assert format_headers(denied_dec) == {
        "X-RateLimit-Limit": "10",
        "X-RateLimit-Remaining": "0",
        "X-RateLimit-Reset": "10",
        "Retry-After": "1",
    }


def test_thread_safety_no_over_consumption():
    clk = ManualClock(100.0)
    lim = TokenBucketLimiter(LimiterConfig(capacity=20, refill_rate=1.0), clock=clk)
    allowed_count = 0
    lock = threading.Lock()
    barrier = threading.Barrier(12)

    def worker():
        nonlocal allowed_count
        barrier.wait(timeout=5.0)
        for _ in range(3):
            if lim.allow("shared", cost=2).allowed:
                with lock:
                    allowed_count += 1

    threads = [threading.Thread(target=worker) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)

    # 20 tokens / cost 2 = exactly 10 allowed calls across 36 attempts
    assert allowed_count == 10
