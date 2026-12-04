# relay — add a total time budget to `call_with_retry` (RELAY-318)

You are working in the `relay` repository (current directory). Notification
workers have a hard 2-second SLA per message, but `call_with_retry` can
currently spend ~10 s sleeping between attempts. Add an optional **total time
budget** to the retry loop. This is a minimal, tightly-scoped patch: other
teams vendor parts of this package.

## Required behaviour (exact contract)

`call_with_retry` gains two new **keyword-only** parameters, appended after
all existing ones (existing parameter names, order, kinds and defaults must not
change):

- `budget: float | None = None` — total seconds the call may take.
  `None` keeps today's behaviour exactly. Any other value must be `> 0`,
  otherwise raise `ValueError` *before* `fn` is called.
- `clock: Callable[[], float] = time.monotonic` — time source.

Semantics when `budget` is set:

1. Read `clock()` once immediately before the first call to `fn`; elapsed
   time is always `clock() - start` (time spent inside `fn` counts).
2. After a retryable failure, if no attempts remain, re-raise that exception
   unchanged (as today) — this check comes first.
3. Otherwise compute the delay exactly as today (backoff, jitter,
   `retry_after` floor). If `elapsed + delay > budget`, do **not** sleep and do
   **not** call `on_retry`; raise `RetryBudgetExceeded` with the triggering
   exception as its `__cause__`. Exactly reaching the budget
   (`elapsed + delay == budget`) is allowed.
4. Otherwise behave as today (`on_retry`, then `sleep(delay)`).

`RetryBudgetExceeded` is a new subclass of `RelayError` defined in
`relay/errors.py`, exported from the `relay` package, with attributes
`attempts` (calls of `fn` made so far), `elapsed` (float, seconds as measured
in step 3) and `budget`. Its constructor signature is
`RetryBudgetExceeded(attempts: int, elapsed: float, budget: float)` and its
message mentions all three values.

Add an entry describing the change under `## [Unreleased]` in `CHANGELOG.md`.

## Scope (enforced by a git-diff check)

You may modify **only**:
`src/relay/retry.py`, `src/relay/errors.py`, `src/relay/__init__.py`,
`CHANGELOG.md`.

Protected — must stay byte-identical: `src/relay/backoff.py` (shared with the
uploader, even though it looks tempting), `src/relay/client.py`, everything
under `tests/`, `pyproject.toml`. No new files (no scratch files, no new
tests), no deletions, no debug prints, no new dependencies. The existing test
suite must keep passing.
