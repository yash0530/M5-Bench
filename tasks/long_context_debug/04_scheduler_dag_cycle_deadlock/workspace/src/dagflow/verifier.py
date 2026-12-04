"""Execution trace and resource conservation invariant verifier."""
from __future__ import annotations

from .graph import WorkflowDAG
from .models import SchedulerResult, TaskState
from .resources import ResourcePool


def verify_execution_invariants(
    dag: WorkflowDAG,
    pool: ResourcePool,
    result: SchedulerResult,
) -> list[str]:
    """Audit ``result`` against DAG dependency, capacity, and termination invariants."""
    issues: list[str] = []

    if not result.completed or result.deadlocked:
        issues.append(f"execution did not complete cleanly (deadlocked={result.deadlocked})")

    for tid, st in result.states.items():
        if not st.is_terminal:
            issues.append(f"task {tid!r} ended in non-terminal state {st.value}")

    for rname, amt in result.leaked_resources.items():
        if amt != 0:
            issues.append(f"resource {rname!r} leaked {amt} units at end of run")

    # Replay trace to verify pool capacities were never exceeded
    sim_held: dict[str, dict[str, int]] = {}
    caps = pool.capacities()
    used = {k: 0 for k in caps}
    for ev in result.trace:
        if ev.new_state is TaskState.RUNNING and ev.old_state is not TaskState.RUNNING:
            req = dag.task(ev.task_id).resources
            sim_held[ev.task_id] = dict(req)
            for k, q in req.items():
                used[k] = used.get(k, 0) + q
                if used[k] > caps.get(k, 0):
                    issues.append(f"tick {ev.tick}: over-allocation on {k}: {used[k]} > {caps.get(k, 0)}")
        elif ev.old_state is TaskState.RUNNING and ev.new_state is not TaskState.RUNNING:
            held = sim_held.pop(ev.task_id, {})
            for k, q in held.items():
                used[k] -= q

    # Check start_tick >= upstream finish_tick for ALL_SUCCESS/NONE_FAILED tasks
    for tid in dag.task_ids():
        rt = result.runtimes[tid]
        if rt.start_tick is None:
            continue
        for up_id in dag.upstream_ids(tid):
            up_rt = result.runtimes[up_id]
            if up_rt.finish_tick is not None and rt.start_tick < up_rt.finish_tick:
                # Only valid if ONE_SUCCESS triggered early before another upstream finished
                if rt.spec.trigger_rule.value != "ONE_SUCCESS":
                    issues.append(
                        f"task {tid!r} started at {rt.start_tick} before upstream {up_id!r} finished at {up_rt.finish_tick}"
                    )

    return issues
