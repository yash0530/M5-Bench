# DagFlow Formal Scheduler Invariants

This specification is normative for `graph.py`, `resources.py`, `policy.py`,
and `scheduler.py`.

## 1. Acyclicity Across All Edge Kinds (`graph.py`)

`WorkflowDAG` edges (`DATA`, `CONTROL`, `FALLBACK`) all constrain execution
order. Therefore:
- `WorkflowDAG.has_cycle()`, `topological_order()`, and `validate()` MUST
  traverse **every** edge regardless of `EdgeKind`.
- `add_edge(edge)` MUST check whether adding `edge` introduces a cycle (or
  self-loop) and raise `CycleDetectedError` **atomically before mutating** the
  stored adjacency lists. Ignoring `CONTROL` or `FALLBACK` edges during cycle
  detection allows cyclic graphs to enter the scheduler and deadlock forever.

## 2. Trigger Rule Evaluation & Terminal Cascading (`policy.py`, `scheduler.py`)

Let `upstream_states` be the list of `TaskState` values for all immediate
upstream parents of a `PENDING` task `T`:

| `TriggerRule` | `RUN` Condition | `UPSTREAM_FAIL` Condition | Otherwise |
| --- | --- | --- | --- |
| `ALL_SUCCESS` | All upstream are `SUCCEEDED` | Any upstream is in `{FAILED, UPSTREAM_FAILED, CANCELLED, SKIPPED}` | `WAIT` |
| `ALL_DONE` | All upstream are terminal (`SUCCEEDED`, `FAILED`, `UPSTREAM_FAILED`, `SKIPPED`, `CANCELLED`) | Never | `WAIT` |
| `NONE_FAILED` | All upstream are terminal AND all are in `{SUCCEEDED, SKIPPED}` | Any upstream is in `{FAILED, UPSTREAM_FAILED, CANCELLED}` | `WAIT` |
| `ONE_SUCCESS` | At least one upstream is `SUCCEEDED` | All upstream are terminal AND none is `SUCCEEDED` | `WAIT` |

### Cascading Propagation Invariant

Whenever any task transitions into **any terminal state** (not only `SUCCEEDED`,
but also `FAILED`, `UPSTREAM_FAILED`, `SKIPPED`, or `CANCELLED`), the scheduler
MUST propagate trigger evaluations downstream to fixed point so:
- `ALL_SUCCESS` / `NONE_FAILED` / `ONE_SUCCESS` dependents promptly transition
  to `UPSTREAM_FAILED` and cascade further downstream, AND
- `ALL_DONE` cleanup/fallback nodes become `READY` even after upstream failures
  or cancellations!

Leaving downstream tasks in `PENDING` after an upstream failure/cancellation
causes permanent scheduler deadlock (`SchedulerDeadlockError`).

## 3. Resource Conservation & Work-Conserving Dispatch (`resources.py`, `scheduler.py`)

1. **No Head-of-Line Blocking**:
   During tick dispatch, `READY` tasks are considered in descending
   `effective_priority` order. If the highest-priority `READY` task cannot fit
   in the remaining `ResourcePool` capacity, the scheduler MUST keep it `READY`
   (allowing it to age) and **continue scanning** lower-priority `READY` tasks
   that *do* fit! Stopping the dispatch loop at the first unschedulable task
   causes avoidable stalls and priority/resource deadlocks.
2. **Immediate Lease Release on Retry & Cancellation**:
   Whenever a `RUNNING` task exits the `RUNNING` state — whether via
   `SUCCEEDED`, `FAILED`, transition to `RETRY_WAIT`, or `cancel_task()` — the
   scheduler MUST immediately call `pool.release(task_id)`. Leaking a lease on
   `RETRY_WAIT` or `CANCELLED` permanently drains cluster capacity and deadlocks
   the retrying task or its peers.
3. **Zero Residual Leases at Termination**:
   When `Scheduler.run()` returns, `pool.allocated_totals()` MUST be all zeros
   and every task in the DAG MUST be in a terminal state.

## 5. Multi-Tier Workflow Validation Checklist

Before committing scheduler changes, verify all invariants hold together:
1. `WorkflowDAG.has_cycle()` and `add_edge()` reject cycles across `DATA`,
   `CONTROL`, and `FALLBACK` edges before mutating graph state.
2. `evaluate_trigger()` never returns `WAIT` once an upstream terminal failure
   makes `ALL_SUCCESS`, `NONE_FAILED`, or `ONE_SUCCESS` unsatisfiable.
3. `Scheduler._propagate_downstream()` cascades from every terminal transition
   (`FAILED`, `UPSTREAM_FAILED`, `CANCELLED`, `SKIPPED`, `SUCCEEDED`).
4. `Scheduler._dispatch_ready()` skips unschedulable high-priority tasks rather
   than breaking out of the tick dispatch loop.
5. `Scheduler` releases leased resources on both `RETRY_WAIT` and `cancel_task()`.
