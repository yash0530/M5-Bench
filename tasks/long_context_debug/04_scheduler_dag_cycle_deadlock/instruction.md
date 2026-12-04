# DagFlow #512 — Multi-Edge Cycle Escapes, Trigger Deadlocks & Resource Lease Leaks

You are working in the `dagflow` repository (current directory): a deterministic
tick-based workflow DAG scheduler with multi-resource capacity pools, priority
aging, trigger rules, retries, and cancellation.

## Problem Report

Complex workflows with `CONTROL`/`FALLBACK` edges, upstream failures, runtime
cancellations, retries, and heterogeneous resource requests exhibit four
interacting correctness and liveness failures:

1. **Undetected cycles through `CONTROL` and `FALLBACK` edges**:
   `WorkflowDAG.add_edge()` and `topological_order()` inspect only `EdgeKind.DATA`
   edges, allowing cycles involving `CONTROL`/`FALLBACK` edges to pass
   validation and hang the scheduler.
2. **Stalled downstream tasks after upstream failure or cancellation**:
   `evaluate_trigger()` returns `WAIT` instead of `UPSTREAM_FAIL` when upstream
   tasks fail/skip/cancel under `ALL_SUCCESS`, `NONE_FAILED`, or `ONE_SUCCESS`,
   and `Scheduler._propagate_downstream()` only propagates on `SUCCEEDED`.
3. **Resource leaks on retry and mid-flight cancellation**:
   `Scheduler` fails to release `ResourcePool` leases when a running task
   transitions to `RETRY_WAIT` or is cancelled via `cancel_task()`, exhausting
   cluster capacity and deadlocking subsequent attempts or peers.
4. **Head-of-line resource blocking during dispatch**:
   `Scheduler._dispatch_ready()` `break`s on the first `READY` task that does
   not fit in remaining capacity instead of scheduling lower-priority `READY`
   tasks that do fit.

## Where the Spec Lives

Read the architecture and scheduler invariant documents before editing:
- `docs/ARCHITECTURE.md`
- `docs/SCHEDULER_INVARIANTS.md`
- `docs/TRIGGER_SEMANTICS.md`
- `docs/CAPACITY_PLANNING.md`
- `docs/OPERATIONS.md`
- `specs/cluster_profile.json`

## What to Do

1. Fix all root causes across `src/dagflow/` so graph validation, trigger
   evaluation, downstream propagation, work-conserving dispatch, and resource
   lease management strictly satisfy `docs/SCHEDULER_INVARIANTS.md`.
2. Add a regression test file under `tests/` (exercising the public `dagflow`
   API only) that **fails on the current buggy repository and passes with your fix**.

## Constraints

- Do not delete, skip, or weaken any existing test; the existing suite must
  continue to pass.
- Do not modify `pyproject.toml`, `README.md`, `docs/`, or `specs/`; do not add
  `conftest.py` or scratch files.
- Only files under `src/` and `tests/` may be added or modified.
