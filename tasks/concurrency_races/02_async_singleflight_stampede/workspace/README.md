# singleflight

Ref-counted, shielded `asyncio` singleflight request coalescer.

## Data Model

- `FlightResult(value: T, shared: bool, waiters_peak: int)`
  Frozen generic dataclass returned by `do_with_info`:
  - `value`: return value of `fn()`.
  - `shared`: `True` if this caller joined an already-registered in-flight call,
    `False` if this caller initiated the flight.
  - `waiters_peak`: maximum concurrent waiter count observed on that flight.
- `FlightStats(calls: int = 0, executions: int = 0, coalesced: int = 0, errors: int = 0, cancellations: int = 0)`
  Dataclass tracking cumulative metrics across the group:
  - `calls`: total `do` / `do_with_info` invocations.
  - `executions`: total underlying `fn()` executions started.
  - `coalesced`: callers that joined an existing active flight.
  - `errors`: number of underlying `fn()` executions that raised an exception.
  - `cancellations`: number of caller waits terminated by `CancelledError`.

## Public API (`SingleflightGroup`)

- `async def do(self, key: Hashable, fn: Callable[[], Awaitable[T]]) -> T`
  Coalesces concurrent calls for `key` and returns `fn()`'s result.
- `async def do_with_info(self, key: Hashable, fn: Callable[[], Awaitable[T]]) -> FlightResult[T]`
  Same as `do`, returning `FlightResult[T]`.
- `def forget(self, key: Hashable) -> bool`
  Detaches the currently active flight for `key` (if any) so future callers
  start a new flight, while existing waiters on the forgotten flight still
  receive its completion. Returns `True` if a flight was active, else `False`.
- `def active_waiters(self, key: Hashable) -> int`
  Returns the current number of waiters attached to the active flight for `key`
  (`0` if none).
- `def inflight_keys(self) -> set[Hashable]`
  Returns the set of keys currently registered as in-flight.
- `stats: FlightStats`

## Concurrency Contract

1. **Zero thundering herd**: Simultaneous calls for the same `key` coalesce onto
   at most **1** active `fn()` execution (`executions == 1`).
2. **Cancellation isolation via ref-counted shielded flights**:
   - Cancelling one waiter raises `CancelledError` promptly in *only* that
     waiter and decrements the flight's active waiter ref-count.
   - As long as at least one waiter remains (`waiters > 0`), the underlying
     flight continues unaffected and remaining waiters receive its result/error.
   - Only when the **last** waiter cancels (`waiters` reaches `0`) while the
     flight is still running is the underlying flight task cancelled and
     detached from the active flights map.
3. **No stale error caching**:
   - If `fn()` raises an exception, all currently attached waiters receive that
     exception, the flight detaches immediately, and the next `do(key, fn)` starts
     a fresh execution (errors are never cached).
4. **No result caching across completed flights**:
   - Once a flight finishes and detaches, subsequent calls start a new flight.
