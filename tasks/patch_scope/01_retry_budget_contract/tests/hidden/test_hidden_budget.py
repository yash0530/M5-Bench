"""Hidden contract tests for RELAY-318 (never shipped to the agent)."""
import inspect
import time

import pytest

import relay
from relay import PermanentError, RelayError, TransientError, call_with_retry
from relay.errors import RetryBudgetExceeded


class World:
    """Manual clock; ``fn`` calls cost ``call_cost`` seconds, sleeps advance time."""

    def __init__(self, call_cost=0.0, t0=1000.0):
        self.t = t0
        self.call_cost = call_cost
        self.slept = []
        self.calls = 0

    def clock(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s

    def fn(self, failures, exc=lambda: TransientError("503")):
        def _fn():
            self.calls += 1
            self.t += self.call_cost
            if self.calls <= failures:
                raise exc()
            return "ok"
        return _fn


def test_signature_contract():
    params = inspect.signature(call_with_retry).parameters
    assert list(params) == ["fn", "attempts", "base_delay", "max_delay", "jitter", "retry_on", "sleep",
                            "rng", "on_retry", "budget", "clock"]
    assert params["fn"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    for name in list(params)[1:]:
        assert params[name].kind is inspect.Parameter.KEYWORD_ONLY, name
    defaults = {k: p.default for k, p in params.items() if k != "fn"}
    assert defaults["attempts"] == 5 and defaults["base_delay"] == 0.1 and defaults["max_delay"] == 5.0
    assert defaults["jitter"] is True and defaults["retry_on"] == (TransientError,)
    assert defaults["sleep"] is time.sleep and defaults["on_retry"] is None
    assert defaults["budget"] is None and defaults["clock"] is time.monotonic


def test_exception_type_and_export():
    assert relay.RetryBudgetExceeded is RetryBudgetExceeded
    assert "RetryBudgetExceeded" in relay.__all__
    assert issubclass(RetryBudgetExceeded, RelayError)
    e = RetryBudgetExceeded(3, 1.25, 2.0)
    assert (e.attempts, e.elapsed, e.budget) == (3, 1.25, 2.0)
    msg = str(e)
    assert "3" in msg and "1.25" in msg and "2" in msg


def test_no_budget_is_unchanged():
    w = World(call_cost=100)
    assert call_with_retry(w.fn(3), jitter=False, base_delay=1, sleep=w.sleep, clock=w.clock) == "ok"
    assert w.slept == [1, 2, 4]


def test_budget_stops_before_overrunning_sleep():
    w = World(call_cost=0.1)
    seen = []
    with pytest.raises(RetryBudgetExceeded) as info:
        call_with_retry(w.fn(10), attempts=10, base_delay=0.5, jitter=False, sleep=w.sleep,
                        clock=w.clock, budget=2.0, on_retry=lambda a, d, e: seen.append(a))
    # t: call1 0.1, sleep .5 -> .6, call2 .7, sleep 1 -> 1.7, call3 1.8, next delay 2 -> 3.8 > 2
    assert w.slept == [0.5, 1.0]
    assert seen == [1, 2]
    exc = info.value
    assert exc.attempts == 3 and w.calls == 3
    assert exc.elapsed == pytest.approx(1.8)
    assert exc.budget == 2.0
    assert isinstance(exc.__cause__, TransientError) and str(exc.__cause__) == "503"


def test_exactly_reaching_budget_is_allowed():
    w = World()
    assert call_with_retry(w.fn(2), base_delay=1, jitter=False, sleep=w.sleep, clock=w.clock, budget=3.0) == "ok"
    assert w.slept == [1, 2]


def test_time_inside_fn_counts():
    w = World(call_cost=1.5)
    with pytest.raises(RetryBudgetExceeded) as info:
        call_with_retry(w.fn(5), base_delay=0.1, jitter=False, sleep=w.sleep, clock=w.clock, budget=1.55)
    assert w.slept == [] and info.value.attempts == 1
    assert info.value.elapsed == pytest.approx(1.5)


def test_start_is_measured_from_call_not_from_epoch():
    w = World(t0=5_000_000.0)
    assert call_with_retry(w.fn(1), base_delay=0.5, jitter=False, sleep=w.sleep, clock=w.clock, budget=1) == "ok"


def test_retry_after_hint_counts_against_budget():
    w = World()
    fn = w.fn(1, lambda: TransientError("429", retry_after=30))
    with pytest.raises(RetryBudgetExceeded) as info:
        call_with_retry(fn, base_delay=0.1, jitter=False, sleep=w.sleep, clock=w.clock, budget=10)
    assert w.slept == []
    assert info.value.__cause__.retry_after == 30


def test_jittered_delay_is_what_counts():
    w = World()
    # jitter halves each delay: 0.5, 1.0, 2.0 ... ; elapsed .5 + 1.0 = 1.5 <= 1.5 ok; then +2 > 1.5
    with pytest.raises(RetryBudgetExceeded):
        call_with_retry(w.fn(9), attempts=9, base_delay=1, rng=lambda: 0.5, sleep=w.sleep, clock=w.clock, budget=1.5)
    assert w.slept == [0.5, 1.0]


def test_attempt_exhaustion_wins_over_budget():
    w = World(call_cost=10)
    with pytest.raises(TransientError) as info:
        call_with_retry(w.fn(9), attempts=1, sleep=w.sleep, clock=w.clock, budget=0.5)
    assert type(info.value) is TransientError
    w2 = World()
    with pytest.raises(TransientError):
        call_with_retry(w2.fn(9), attempts=3, base_delay=0.1, jitter=False, sleep=w2.sleep, clock=w2.clock,
                        budget=100)
    assert w2.calls == 3


def test_permanent_error_not_wrapped():
    w = World()
    with pytest.raises(PermanentError):
        call_with_retry(w.fn(1, lambda: PermanentError("400")), sleep=w.sleep, clock=w.clock, budget=0.001)


@pytest.mark.parametrize("bad", [0, -1, -0.5, 0.0])
def test_budget_validation_happens_before_calling(bad):
    called = []
    with pytest.raises(ValueError):
        call_with_retry(lambda: called.append(1), budget=bad)
    assert called == []


def test_success_within_budget_returns_value():
    w = World(call_cost=0.01)
    assert call_with_retry(w.fn(0), clock=w.clock, sleep=w.sleep, budget=0.001) == "ok"


def test_default_clock_is_monotonic_and_works():
    calls = []

    def fn():
        calls.append(1)
        raise TransientError("x", retry_after=60)

    t0 = time.monotonic()
    with pytest.raises(RetryBudgetExceeded):
        call_with_retry(fn, budget=0.5, sleep=lambda s: pytest.fail("must not sleep"))
    assert time.monotonic() - t0 < 5 and calls == [1]
