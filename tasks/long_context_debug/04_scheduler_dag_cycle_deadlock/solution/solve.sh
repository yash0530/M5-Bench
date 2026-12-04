#!/usr/bin/env bash
# Oracle fix for DagFlow #512:
# 1. graph.py: detect cycles across ALL EdgeKinds (DATA, CONTROL, FALLBACK)
# 2. policy.py: return UPSTREAM_FAIL when upstream terminal states make ALL_SUCCESS/NONE_FAILED/ONE_SUCCESS unsatisfiable
# 3. scheduler.py: propagate downstream on all terminal transitions, release resources on RETRY_WAIT & cancel_task, and use work-conserving dispatch (continue instead of break)
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path


def sub(path: str, old: str, new: str) -> None:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    assert text.count(old) == 1, (path, old)
    p.write_text(text.replace(old, new), encoding="utf-8")


sub(
    "src/dagflow/graph.py",
    '''    def _reachable_data_path(self, start: str, target: str) -> bool:
        """Return True if ``target`` is reachable from ``start`` along DATA edges."""
        seen: set[str] = set()
        queue: deque[str] = deque([start])
        while queue:
            cur = queue.popleft()
            if cur == target:
                return True
            if cur in seen:
                continue
            seen.add(cur)
            for edge in self._downstream[cur]:
                if edge.kind is EdgeKind.DATA and edge.downstream not in seen:
                    queue.append(edge.downstream)
        return False

    def add_edge(self, upstream: str, downstream: str, kind: EdgeKind = EdgeKind.DATA) -> Edge:
        """Add dependency ``upstream -> downstream`` after checking for cycles."""
        self.task(upstream)
        self.task(downstream)
        if upstream == downstream:
            raise CycleDetectedError(f"self-loop on {upstream!r}")

        # BUG: Only checks reachability along EdgeKind.DATA, ignoring CONTROL and FALLBACK edges!
        if kind is EdgeKind.DATA and self._reachable_data_path(downstream, upstream):
            raise CycleDetectedError(f"adding edge {upstream}->{downstream} ({kind.value}) creates a cycle")''',
    '''    def _reachable(self, start: str, target: str) -> bool:
        """Return True if ``target`` is reachable from ``start`` along any dependency edge."""
        seen: set[str] = set()
        queue: deque[str] = deque([start])
        while queue:
            cur = queue.popleft()
            if cur == target:
                return True
            if cur in seen:
                continue
            seen.add(cur)
            for edge in self._downstream[cur]:
                if edge.downstream not in seen:
                    queue.append(edge.downstream)
        return False

    def add_edge(self, upstream: str, downstream: str, kind: EdgeKind = EdgeKind.DATA) -> Edge:
        """Add dependency ``upstream -> downstream`` after checking for cycles."""
        self.task(upstream)
        self.task(downstream)
        if upstream == downstream:
            raise CycleDetectedError(f"self-loop on {upstream!r}")

        if self._reachable(downstream, upstream):
            raise CycleDetectedError(f"adding edge {upstream}->{downstream} ({kind.value}) creates a cycle")''',
)

sub(
    "src/dagflow/graph.py",
    '''    def topological_order(self) -> list[str]:
        """Return deterministic topological ordering of all tasks; raise CycleDetectedError on cycles."""
        # BUG: Computes in-degree and traversal using only EdgeKind.DATA edges!
        indeg: dict[str, int] = {tid: 0 for tid in self._tasks}
        for e in self._edges:
            if e.kind is EdgeKind.DATA:
                indeg[e.downstream] += 1

        ready = sorted(tid for tid, deg in indeg.items() if deg == 0)
        order: list[str] = []
        while ready:
            cur = ready.pop(0)
            order.append(cur)
            for e in self._downstream[cur]:
                if e.kind is not EdgeKind.DATA:
                    continue
                indeg[e.downstream] -= 1''',
    '''    def topological_order(self) -> list[str]:
        """Return deterministic topological ordering of all tasks; raise CycleDetectedError on cycles."""
        indeg: dict[str, int] = {tid: 0 for tid in self._tasks}
        for e in self._edges:
            indeg[e.downstream] += 1

        ready = sorted(tid for tid, deg in indeg.items() if deg == 0)
        order: list[str] = []
        while ready:
            cur = ready.pop(0)
            order.append(cur)
            for e in self._downstream[cur]:
                indeg[e.downstream] -= 1''',
)

sub(
    "src/dagflow/policy.py",
    '''    if rule is TriggerRule.ALL_SUCCESS:
        if all(s is TaskState.SUCCEEDED for s in upstream_states):
            return TriggerDecision.RUN
        # BUG: Returns WAIT instead of UPSTREAM_FAIL when an upstream fails/skips/cancels!
        return TriggerDecision.WAIT

    if rule is TriggerRule.ALL_DONE:
        if all(s.is_terminal for s in upstream_states):
            return TriggerDecision.RUN
        return TriggerDecision.WAIT

    if rule is TriggerRule.NONE_FAILED:
        if all(s.is_terminal for s in upstream_states):
            if any(s in _FAIL_STATES for s in upstream_states):
                return TriggerDecision.WAIT  # BUG: stalls instead of UPSTREAM_FAIL!
            return TriggerDecision.RUN
        return TriggerDecision.WAIT

    if rule is TriggerRule.ONE_SUCCESS:
        if any(s is TaskState.SUCCEEDED for s in upstream_states):
            return TriggerDecision.RUN
        if all(s.is_terminal for s in upstream_states):
            return TriggerDecision.WAIT  # BUG: stalls instead of UPSTREAM_FAIL!
        return TriggerDecision.WAIT''',
    '''    if rule is TriggerRule.ALL_SUCCESS:
        if all(s is TaskState.SUCCEEDED for s in upstream_states):
            return TriggerDecision.RUN
        if any(s in _NON_SUCCESS_TERMINAL for s in upstream_states):
            return TriggerDecision.UPSTREAM_FAIL
        return TriggerDecision.WAIT

    if rule is TriggerRule.ALL_DONE:
        if all(s.is_terminal for s in upstream_states):
            return TriggerDecision.RUN
        return TriggerDecision.WAIT

    if rule is TriggerRule.NONE_FAILED:
        if all(s.is_terminal for s in upstream_states):
            if any(s in _FAIL_STATES for s in upstream_states):
                return TriggerDecision.UPSTREAM_FAIL
            return TriggerDecision.RUN
        return TriggerDecision.WAIT

    if rule is TriggerRule.ONE_SUCCESS:
        if any(s is TaskState.SUCCEEDED for s in upstream_states):
            return TriggerDecision.RUN
        if all(s.is_terminal for s in upstream_states):
            return TriggerDecision.UPSTREAM_FAIL
        return TriggerDecision.WAIT''',
)

sub(
    "src/dagflow/scheduler.py",
    '''        for tid in seed_tasks:
            # BUG 1: Only propagates downstream triggers when upstream SUCCEEDED,
            # leaving downstream tasks stuck in PENDING on FAILED/CANCELLED/SKIPPED!
            if self.runtimes[tid].state is TaskState.SUCCEEDED:
                for ds in self.dag.downstream_ids(tid):
                    queue.append(ds)''',
    '''        for tid in seed_tasks:
            if self.runtimes[tid].state.is_terminal:
                for ds in self.dag.downstream_ids(tid):
                    queue.append(ds)''',
)

sub(
    "src/dagflow/scheduler.py",
    '''    def cancel_task(self, task_id: str, reason: str = "cancelled") -> None:
        """Cancel a non-terminal task immediately."""
        rt = self.runtimes[task_id]
        if rt.state.is_terminal:
            return
        # BUG 2: Does not release leased resources when cancelling a RUNNING task!
        self._transition(task_id, TaskState.CANCELLED, reason)''',
    '''    def cancel_task(self, task_id: str, reason: str = "cancelled") -> None:
        """Cancel a non-terminal task immediately and release any held resources."""
        rt = self.runtimes[task_id]
        if rt.state.is_terminal:
            return
        if rt.state is TaskState.RUNNING:
            self.pool.release(task_id)
        self._transition(task_id, TaskState.CANCELLED, reason)''',
)

sub(
    "src/dagflow/scheduler.py",
    '''                if rt.attempts <= rt.spec.max_retries:
                    # BUG 3: Forgets to release resources before entering RETRY_WAIT!
                    delay = compute_retry_delay(rt.spec.retry_backoff_ticks, rt.attempts)''',
    '''                if rt.attempts <= rt.spec.max_retries:
                    self.pool.release(tid)
                    delay = compute_retry_delay(rt.spec.retry_backoff_ticks, rt.attempts)''',
)

sub(
    "src/dagflow/scheduler.py",
    '''            if not self.pool.acquire(tid, rt.spec.resources):
                # BUG 4: Head-of-line blocking! Breaks instead of scanning lower-priority
                # READY tasks that can fit in remaining cluster capacity.
                break''',
    '''            if not self.pool.acquire(tid, rt.spec.resources):
                continue''',
)
PYEOF

cat > tests/test_cycle_trigger_and_resource_regression.py <<'PYEOF'
"""Regression tests for DagFlow #512: non-DATA cycles, upstream failure cascades, retries, and HOL."""
import pytest

from dagflow import (
    CycleDetectedError,
    EdgeKind,
    ResourcePool,
    Scheduler,
    TaskSpec,
    TaskState,
    TriggerRule,
    WorkflowDAG,
    make_attempt_executor,
    verify_execution_invariants,
)


def test_control_and_fallback_cycles_are_rejected():
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("a"))
    dag.add_task(TaskSpec("b"))
    dag.add_edge("a", "b", EdgeKind.CONTROL)
    with pytest.raises(CycleDetectedError):
        dag.add_edge("b", "a", EdgeKind.FALLBACK)
    assert not dag.has_cycle()


def test_failure_cascade_retry_release_and_work_conserving_dispatch():
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("flaky", duration_ticks=1, priority=10, max_retries=1, retry_backoff_ticks=1, resources={"gpu": 2}))
    dag.add_task(TaskSpec("fail_perm", duration_ticks=1, priority=9, resources={"cpu": 1}))
    dag.add_task(TaskSpec("blocked", duration_ticks=1, priority=8, resources={"cpu": 1}))
    dag.add_task(TaskSpec("cleanup", duration_ticks=1, priority=1, resources={"cpu": 1}, trigger_rule=TriggerRule.ALL_DONE))
    dag.add_edge("fail_perm", "blocked", EdgeKind.DATA)
    dag.add_edge("blocked", "cleanup", EdgeKind.FALLBACK)

    pool = ResourcePool({"gpu": 2, "cpu": 4})
    res = Scheduler(dag, pool).run(make_attempt_executor({"flaky": {1}, "fail_perm": {1}}))
    assert res.completed is True
    assert res.states["flaky"] is TaskState.SUCCEEDED
    assert res.states["fail_perm"] is TaskState.FAILED
    assert res.states["blocked"] is TaskState.UPSTREAM_FAILED
    assert res.states["cleanup"] is TaskState.SUCCEEDED
    assert verify_execution_invariants(dag, pool, res) == []

    # Work-conserving dispatch avoids head-of-line blocking
    dag2 = WorkflowDAG()
    dag2.add_task(TaskSpec("hold", duration_ticks=3, priority=20, resources={"gpu": 1}))
    dag2.add_task(TaskSpec("big", duration_ticks=1, priority=10, resources={"gpu": 2}))
    dag2.add_task(TaskSpec("small", duration_ticks=1, priority=1, resources={"cpu": 1}))
    pool2 = ResourcePool({"gpu": 2, "cpu": 2})
    res2 = Scheduler(dag2, pool2).run()
    assert res2.runtimes["small"].start_tick == 0
PYEOF
