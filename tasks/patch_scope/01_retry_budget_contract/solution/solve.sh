#!/usr/bin/env bash
# Oracle for RELAY-318: budget-aware retry loop with a strict, minimal diff.
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path


def sub(path, old, new):
    p = Path(path)
    text = p.read_text()
    assert text.count(old) == 1, (path, old)
    p.write_text(text.replace(old, new))


Path("src/relay/errors.py").write_text(Path("src/relay/errors.py").read_text() + '''

class RetryBudgetExceeded(RelayError):
    """The next retry would overrun ``call_with_retry(budget=...)``.

    ``__cause__`` is the retryable exception that triggered the retry.
    """

    def __init__(self, attempts: int, elapsed: float, budget: float) -> None:
        super().__init__(
            f"retry budget of {budget:g}s exceeded after {attempts} attempt(s) ({elapsed:.3f}s elapsed)"
        )
        self.attempts = attempts
        self.elapsed = elapsed
        self.budget = budget
''')

sub("src/relay/__init__.py",
    "from .errors import PermanentError, RelayError, TransientError\n",
    "from .errors import PermanentError, RelayError, RetryBudgetExceeded, TransientError\n")
sub("src/relay/__init__.py",
    '__all__ = ["PermanentError", "RelayClient", "RelayError", "TransientError", "call_with_retry"]\n',
    '__all__ = [\n    "PermanentError", "RelayClient", "RelayError", "RetryBudgetExceeded", "TransientError",\n'
    '    "call_with_retry",\n]\n')

R = "src/relay/retry.py"
sub(R, "from .errors import TransientError\n", "from .errors import RetryBudgetExceeded, TransientError\n")
sub(R, "    on_retry: OnRetry | None = None,\n) -> T:\n",
       "    on_retry: OnRetry | None = None,\n"
       "    budget: float | None = None,\n"
       "    clock: Callable[[], float] = time.monotonic,\n"
       ") -> T:\n")
sub(R, "      exhausted the last exception is re-raised unchanged.\n",
       "      exhausted the last exception is re-raised unchanged.\n"
       "    * ``budget`` (seconds, measured with ``clock`` from just before the first\n"
       "      call) caps total time: if the next wait would end past the budget we\n"
       "      raise ``RetryBudgetExceeded`` (``__cause__`` = last error) instead of\n"
       "      sleeping.\n")
sub(R, '        raise ValueError("attempts must be >= 1")\n    for attempt',
       '        raise ValueError("attempts must be >= 1")\n'
       '    if budget is not None and not budget > 0:\n'
       '        raise ValueError("budget must be > 0 or None")\n'
       '    start = clock() if budget is not None else 0.0\n'
       '    for attempt')
sub(R, "                delay = max(delay, hint)\n            if on_retry",
       "                delay = max(delay, hint)\n"
       "            if budget is not None:\n"
       "                elapsed = clock() - start\n"
       "                if elapsed + delay > budget:\n"
       "                    raise RetryBudgetExceeded(attempt, elapsed, budget) from exc\n"
       "            if on_retry")

sub("CHANGELOG.md", "## [Unreleased]\n",
    "## [Unreleased]\n\n### Added\n"
    "- `call_with_retry(budget=..., clock=...)`: optional total time budget; raises\n"
    "  `RetryBudgetExceeded` instead of sleeping past it (RELAY-318).\n")
PYEOF
