# actorsys

Bounded `asyncio` partitioned actor dispatcher with per-key FIFO ordering,
producer backpressure, and graceful drain.

## Data Model

- `DispatcherClosedError(Exception)`
  Raised by `submit()` once `drain()` has begun or completed.
- `DispatcherStats(accepted: int = 0, processed: int = 0, failed: int = 0, rejected: int = 0, max_mailbox_depth: int = 0)`
  - `accepted`: messages successfully enqueued into a partition mailbox.
  - `processed`: messages whose `handler(key, payload)` returned normally.
  - `failed`: messages whose `handler(key, payload)` raised an exception.
  - `rejected`: `submit()` calls rejected with `DispatcherClosedError`.
  - `max_mailbox_depth`: peak queue depth observed in any single partition.

## Public API (`PartitionedDispatcher`)

- `PartitionedDispatcher(handler: Callable[[Hashable, Any], Awaitable[Any]], *, num_partitions: int = 4, mailbox_size: int = 16)`
  - Raises `ValueError` if `num_partitions < 1` or `mailbox_size < 1`.
  - Supports `async with PartitionedDispatcher(...) as disp:` (starts on enter,
    drains on exit).
- `async def start() -> None`
  Idempotently starts partition worker tasks. (`submit()` also auto-starts if
  not yet started.)
- `def partition_for(key: Hashable) -> int`
  Deterministic partition index in `[0, num_partitions)`.
- `def partition_depth(partition_id: int) -> int`
  Current queued message count in `partition_id`.
- `def total_queued() -> int`
  Total messages currently queued across all partitions.
- `async def submit(key: Hashable, payload: Any) -> asyncio.Future[Any]`
  Enqueues `(key, payload)` into `partition_for(key)`'s bounded FIFO mailbox and
  returns an `asyncio.Future` that resolves to `handler(key, payload)`'s return
  value (or exception).
  - Applies async backpressure when the target partition already holds
    `mailbox_size` queued items, suspending until a slot opens or `drain()`
    starts.
  - If `drain()` has started (including while a producer was suspended on
    backpressure), increments `stats.rejected` and raises
    `DispatcherClosedError`.
- `async def drain() -> None`
  Initiates graceful shutdown:
  - Immediately rejects new and blocked `submit()` callers with
    `DispatcherClosedError`.
  - Processes every already-accepted message to completion in strict per-key
    FIFO order (even when mailboxes are full at `mailbox_size` or handlers raise
    exceptions).
  - Never drops accepted messages or deadlocks; idempotent and safe under
    concurrent `drain()` calls.

## Concurrency Invariants

1. **Strict per-key FIFO**: All messages for the same `key` execute sequentially
   in submission order (`handler(key, m1)` finishes before `handler(key, m2)`
   starts).
2. **Bounded mailbox backpressure**: No partition queue ever exceeds
   `mailbox_size` items (`stats.max_mailbox_depth <= mailbox_size`).
3. **Zero dropped messages & zero drain deadlock**: Every accepted message
   completes before `drain()` returns, regardless of mailbox fullness or handler
   failures.
