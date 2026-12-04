# DagFlow — Deterministic DAG Workflow & Resource Scheduler

`dagflow` is an offline tick-based workflow DAG scheduler supporting multi-resource
capacity pools, priority aging, retry backoff, conditional trigger rules, runtime
task cancellation, and execution trace verification.

## Architecture

1. **Workflow Graph (`dagflow.graph`)**:
   Directed acyclic graph supporting `DATA`, `CONTROL`, and `FALLBACK` edges,
   incremental edge addition, topological ordering, and cycle rejection.

2. **Resource Pool (`dagflow.resources`)**:
   Atomic multi-resource lease manager tracking named capacities (`cpu`, `mem_gb`,
   `gpu`, `io_slot`, etc.) per running task.

3. **Scheduling Policy (`dagflow.policy`)**:
   Evaluates upstream `TriggerRule` predicates (`ALL_SUCCESS`, `ALL_DONE`,
   `ONE_SUCCESS`, `NONE_FAILED`), computes aged effective priority, and
   calculates deterministic retry backoff ticks.

4. **Scheduler Engine (`dagflow.scheduler`)**:
   Tick-driven discrete-time execution engine handling completions, retries,
   cancellations, downstream cascade transitions, and work-conserving dispatch.

5. **Trace Verifier & Metrics (`dagflow.verifier`, `dagflow.metrics`)**:
   Audits execution traces for resource conservation, zero leaked leases,
   dependency ordering, and clean termination.

## Running Tests

```bash
pytest -q
```

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- [docs/SCHEDULER_INVARIANTS.md](docs/SCHEDULER_INVARIANTS.md)
- [specs/cluster_profile.json](specs/cluster_profile.json)
