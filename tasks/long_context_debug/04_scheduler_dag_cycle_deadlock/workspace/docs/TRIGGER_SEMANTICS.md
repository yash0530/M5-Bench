# DagFlow Trigger Semantics & Worked Execution Traces

## 1. Upstream State Combinations

Consider a downstream node `C` with two parents `A` and `B`:

| `A.state` | `B.state` | `ALL_SUCCESS` | `ALL_DONE` | `NONE_FAILED` | `ONE_SUCCESS` |
| --- | --- | --- | --- | --- | --- |
| `SUCCEEDED` | `SUCCEEDED` | `RUN` | `RUN` | `RUN` | `RUN` |
| `SUCCEEDED` | `SKIPPED` | `UPSTREAM_FAIL` | `RUN` | `RUN` | `RUN` |
| `SUCCEEDED` | `FAILED` | `UPSTREAM_FAIL` | `RUN` | `UPSTREAM_FAIL` | `RUN` |
| `FAILED` | `RUNNING` | `UPSTREAM_FAIL` | `WAIT` | `WAIT` | `WAIT` |
| `FAILED` | `CANCELLED` | `UPSTREAM_FAIL` | `RUN` | `UPSTREAM_FAIL` | `UPSTREAM_FAIL` |
| `UPSTREAM_FAILED` | `SUCCEEDED` | `UPSTREAM_FAIL` | `RUN` | `UPSTREAM_FAIL` | `RUN` |

Notice why `ALL_SUCCESS` transitions to `UPSTREAM_FAIL` immediately when **any**
parent enters `{FAILED, UPSTREAM_FAILED, CANCELLED, SKIPPED}`: there is no
possible future execution where all parents become `SUCCEEDED`, so waiting for
siblings wastes ticks or prevents cascading cleanup nodes (`ALL_DONE`) from
running promptly.

Similarly, for `ONE_SUCCESS`:
- As soon as *any* parent is `SUCCEEDED`, `ONE_SUCCESS` returns `RUN` immediately.
- If *all* parents are terminal and none is `SUCCEEDED`, `ONE_SUCCESS` MUST
  return `UPSTREAM_FAIL` (not `WAIT`!).

## 2. Worked Resource Contention & Retry Trace

Suppose cluster capacity is `{"gpu": 2, "cpu": 4}`:
1. Tick `0`: `T_hold` (`gpu=1`, `duration=2`) and `T_big` (`gpu=2`, `priority=10`)
   and `T_small` (`cpu=1`, `priority=1`) are `READY`.
   - `T_big` cannot fit (`gpu` available = `2 - 0 = 2` before `T_hold`, or if `T_hold`
     has higher priority `12`, `T_hold` takes `gpu=1` leaving `gpu=1, cpu=4`).
   - Next in priority is `T_big` (`gpu=2`), which cannot fit (`1 < 2`).
   - Dispatch MUST NOT `break`; it MUST continue to `T_small` (`cpu=1`),
     starting `T_small` at tick `0`!
2. Tick `1`: Suppose a running task `T_retry` holding `gpu=2` fails its first
   attempt with `max_retries=1, retry_backoff_ticks=1`.
   - At tick `1`, `T_retry` transitions `RUNNING -> RETRY_WAIT` (`retry_ready_tick=2`)
     and MUST release `gpu=2` immediately so `pool.available()["gpu"] == 2`
     during tick `1`, and `T_retry` can re-acquire `gpu=2` at tick `2`.
3. Tick `2`: If `T_run` holding `gpu=2` is cancelled via `cancel_task("T_run")`,
   `pool.release("T_run")` MUST restore `gpu=2` immediately so waiting peers
   can dispatch without deadlocking.
