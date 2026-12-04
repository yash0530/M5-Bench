# DagFlow Capacity Planning & Utilization Auditing

## Timeline Utilization Analysis (`dagflow.audit`)

`compute_resource_timeline(dag, pool, result)` reconstructs per-tick active
allocations across every resource dimension (`cpu`, `mem_gb`, `gpu`, `io_slot`),
reporting peak utilization percentages, per-task queue wait percentiles, and
starvation detection (any `READY` task waiting beyond `max_acceptable_wait`).

## Workflow Pattern Templates (`dagflow.templates`)

Standardized DAG constructors:
- `build_scatter_gather_dag`: fan-out `N` parallel shards and fan-in reducer
- `build_canary_rollout_dag`: `canary` -> `verify` -> `promote` with `ALL_DONE` rollback hook
- `build_multi_tier_etl_dag`: two-tier extraction/join/load pipeline with configurable resources
