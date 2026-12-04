import pytest

from relay import PermanentError, TransientError, call_with_retry


class Flaky:
    def __init__(self, failures, exc_factory=lambda: TransientError("503")):
        self.failures, self.exc_factory, self.calls = failures, exc_factory, 0

    def __call__(self):
        self.calls += 1
        if self.calls <= self.failures:
            raise self.exc_factory()
        return "ok"


def test_succeeds_after_retries_with_exponential_schedule():
    slept = []
    fn = Flaky(3)
    assert call_with_retry(fn, base_delay=0.1, jitter=False, sleep=slept.append) == "ok"
    assert fn.calls == 4
    assert slept == [0.1, 0.2, 0.4]


def test_delay_is_capped():
    slept = []
    call_with_retry(Flaky(4), base_delay=1, max_delay=3, jitter=False, sleep=slept.append)
    assert slept == [1, 2, 3, 3]


def test_jitter_uses_rng():
    slept = []
    call_with_retry(Flaky(2), base_delay=1, rng=lambda: 0.5, sleep=slept.append)
    assert slept == [0.5, 1.0]


def test_retry_after_hint_is_a_floor():
    slept = []
    fn = Flaky(1, lambda: TransientError("429", retry_after=7))
    call_with_retry(fn, base_delay=0.1, jitter=False, sleep=slept.append)
    assert slept == [7]


def test_exhaustion_reraises_last_error():
    fn = Flaky(10)
    with pytest.raises(TransientError, match="503"):
        call_with_retry(fn, attempts=3, jitter=False, sleep=lambda s: None)
    assert fn.calls == 3


def test_permanent_errors_are_not_retried():
    fn = Flaky(1, lambda: PermanentError("400"))
    with pytest.raises(PermanentError):
        call_with_retry(fn, sleep=lambda s: pytest.fail("slept"))
    assert fn.calls == 1


def test_on_retry_callback():
    seen = []
    call_with_retry(Flaky(2), jitter=False, base_delay=1, sleep=lambda s: None,
                    on_retry=lambda a, d, e: seen.append((a, d, str(e))))
    assert seen == [(1, 1, "503"), (2, 2, "503")]


def test_attempts_validation():
    with pytest.raises(ValueError):
        call_with_retry(lambda: 1, attempts=0)
