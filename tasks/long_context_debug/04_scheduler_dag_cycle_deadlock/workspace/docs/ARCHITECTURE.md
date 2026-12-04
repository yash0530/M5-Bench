# DagFlow Architecture

## 1. Task State Machine

Every task in a `WorkflowDAG` progresses through deterministic states:

```
PENDING ──(trigger=RUN)──▶ READY ──(pool.acquire)──▶ RUNNING
   │                                                    │
   ├─(trigger=UPSTREAM_FAIL)──▶ UPSTREAM_FAILED         ├─(ok)──▶ SUCCEEDED
   │                                                    ├─(err & retries>0)──▶ RETRY_WAIT ──▶ READY
   └─(cancelled)──▶ CANCELLED                           ├─(err & retries==0)──▶ FAILED
                                                        └─(cancelled)──▶ CANCELLED
```

Terminal states are: `SUCCEEDED`, `FAILED`, `UPSTREAM_FAILED`, `SKIPPED`, `CANCELLED`.
Non-terminal states are: `PENDING`, `READY`, `RUNNING`, `RETRY_WAIT`.

## 2. Edge Semantics

Edges `(upstream -> downstream)` may carry one of three `EdgeKind` labels:
- `EdgeKind.DATA`: data-flow dependency.
- `EdgeKind.CONTROL`: ordering barrier without payload transfer.
- `EdgeKind.FALLBACK`: cleanup / compensation edge (typically paired with
  `TriggerRule.ALL_DONE` on the downstream node).

All three edge kinds constrain execution order and **participate equally in
acyclicity validation**.

## 3. Tick Execution Loop

At each discrete tick `t = 0, 1, 2, ...`:
1. Advance running tasks whose `remaining_ticks == 0` -> complete (`SUCCEEDED`
   or fail -> `RETRY_WAIT` / `FAILED`), releasing held resource leases.
2. Promote `RETRY_WAIT` tasks whose `retry_ready_tick <= t` to `READY`.
3. Re-evaluate `PENDING` tasks whose upstream states changed -> `READY` or
   `UPSTREAM_FAILED` (cascading down the DAG until fixed point).
4. Dispatch `READY` tasks in descending `effective_priority` order whenever
   `ResourcePool` can satisfy their resource request.
5. Decrement `remaining_ticks` of running tasks / advance `t -> t + 1`.
