# DagFlow Operations & Troubleshooting Guide

## Critical Path & Cluster Sizing

Use `dagflow.loader.estimate_critical_path_ticks(dag)` to compute the minimum
theoretical makespan under infinite resources, and compare against
`compute_run_metrics(result).makespan_ticks` to diagnose resource contention.

## Common Deadlock Signatures

1. **Silent Cycle Across `CONTROL` / `FALLBACK` Edges**:
   If `WorkflowDAG.has_cycle()` traverses only `EdgeKind.DATA` edges, a cycle
   closed by a `CONTROL` or `FALLBACK` edge stalls in `PENDING` until `max_ticks`.
2. **Stuck `PENDING` Downstream After Upstream Failure**:
   `ALL_SUCCESS`, `NONE_FAILED`, and `ONE_SUCCESS` rules must evaluate to
   `UPSTREAM_FAIL` (not `WAIT`) when upstream tasks fail or cancel, and
   `Scheduler` must propagate downstream on all terminal transitions.
3. **Capacity Exhaustion After Retry or Cancellation**:
   Whenever a `RUNNING` task exits `RUNNING` (retry or `cancel_task`), its
   held `ResourcePool` lease must be returned immediately.
4. **Head-of-Line Priority Stall**:
   When a high-priority `READY` task cannot fit in remaining capacity, the
   dispatch loop must continue scanning lower-priority `READY` tasks that fit.
