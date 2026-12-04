"""Deterministic tick-based DAG workflow scheduler."""
from __future__ import annotations

from collections import deque
from typing import Callable

from .errors import SchedulerDeadlockError
from .graph import WorkflowDAG
from .models import (
    SchedulerConfig,
    SchedulerResult,
    TaskRuntime,
    TaskState,
    TraceEvent,
)
from .policy import TriggerDecision, compute_retry_delay, effective_priority, evaluate_trigger
from .resources import ResourcePool

TaskExecutor = Callable[[str, int], bool]
TickHook = Callable[[int, "Scheduler"], None]


class Scheduler:
    """Discrete-time DAG scheduler with resource pools, retries, and cancellation."""

    def __init__(
        self,
        dag: WorkflowDAG,
        pool: ResourcePool,
        config: SchedulerConfig | None = None,
    ) -> None:
        dag.validate()
        for tid in dag.task_ids():
            pool.validate_request(dag.task(tid).resources)

        self.dag = dag
        self.pool = pool
        self.config = config or SchedulerConfig()
        self.tick = 0
        self.runtimes: dict[str, TaskRuntime] = {
            tid: TaskRuntime(spec=dag.task(tid)) for tid in dag.task_ids()
        }
        self.trace: list[TraceEvent] = []

        # Promote root tasks to READY at tick 0
        for tid in self.dag.task_ids():
            if not self.dag.upstream_ids(tid):
                self._transition(tid, TaskState.READY, "root")
                self.runtimes[tid].ready_since_tick = 0

    def _transition(self, task_id: str, new_state: TaskState, detail: str = "") -> None:
        rt = self.runtimes[task_id]
        old = rt.state
        if old is new_state:
            return
        rt.state = new_state
        self.trace.append(
            TraceEvent(
                tick=self.tick,
                task_id=task_id,
                old_state=old,
                new_state=new_state,
                detail=detail,
            )
        )

    def _propagate_downstream(self, seed_tasks: list[str]) -> None:
        """Evaluate downstream PENDING tasks reachable from ``seed_tasks``."""
        queue: deque[str] = deque()
        for tid in seed_tasks:
            # BUG 1: Only propagates downstream triggers when upstream SUCCEEDED,
            # leaving downstream tasks stuck in PENDING on FAILED/CANCELLED/SKIPPED!
            if self.runtimes[tid].state is TaskState.SUCCEEDED:
                for ds in self.dag.downstream_ids(tid):
                    queue.append(ds)

        visited_in_pass: set[str] = set()
        while queue:
            cur = queue.popleft()
            if cur in visited_in_pass:
                continue
            rt = self.runtimes[cur]
            if rt.state is not TaskState.PENDING:
                continue
            up_states = [self.runtimes[u].state for u in self.dag.upstream_ids(cur)]
            decision = evaluate_trigger(rt.spec.trigger_rule, up_states)
            if decision is TriggerDecision.RUN:
                visited_in_pass.add(cur)
                self._transition(cur, TaskState.READY, "trigger_run")
                rt.ready_since_tick = self.tick
            elif decision is TriggerDecision.UPSTREAM_FAIL:
                visited_in_pass.add(cur)
                self._transition(cur, TaskState.UPSTREAM_FAILED, "upstream_failed")
                rt.finish_tick = self.tick
                for ds in self.dag.downstream_ids(cur):
                    queue.append(ds)

    def cancel_task(self, task_id: str, reason: str = "cancelled") -> None:
        """Cancel a non-terminal task immediately."""
        rt = self.runtimes[task_id]
        if rt.state.is_terminal:
            return
        # BUG 2: Does not release leased resources when cancelling a RUNNING task!
        self._transition(task_id, TaskState.CANCELLED, reason)
        rt.finish_tick = self.tick
        self._propagate_downstream([task_id])

    def _complete_running_tasks(self, executor: TaskExecutor) -> list[str]:
        newly_terminal: list[str] = []
        for tid in sorted(self.runtimes):
            rt = self.runtimes[tid]
            if rt.state is not TaskState.RUNNING or rt.remaining_ticks > 0:
                continue
            ok = executor(tid, rt.attempts)
            if ok:
                self.pool.release(tid)
                self._transition(tid, TaskState.SUCCEEDED, f"attempt={rt.attempts}")
                rt.finish_tick = self.tick
                newly_terminal.append(tid)
            else:
                if rt.attempts <= rt.spec.max_retries:
                    # BUG 3: Forgets to release resources before entering RETRY_WAIT!
                    delay = compute_retry_delay(rt.spec.retry_backoff_ticks, rt.attempts)
                    rt.retry_ready_tick = self.tick + delay
                    self._transition(tid, TaskState.RETRY_WAIT, f"retry_at={rt.retry_ready_tick}")
                else:
                    self.pool.release(tid)
                    self._transition(tid, TaskState.FAILED, f"exhausted_attempts={rt.attempts}")
                    rt.finish_tick = self.tick
                    newly_terminal.append(tid)
        return newly_terminal

    def _promote_retries(self) -> None:
        for tid in sorted(self.runtimes):
            rt = self.runtimes[tid]
            if rt.state is TaskState.RETRY_WAIT and rt.retry_ready_tick is not None and rt.retry_ready_tick <= self.tick:
                self._transition(tid, TaskState.READY, "retry_ready")
                rt.ready_since_tick = self.tick
                rt.retry_ready_tick = None

    def _dispatch_ready(self) -> None:
        ready_ids = [tid for tid, rt in self.runtimes.items() if rt.state is TaskState.READY]
        ready_ids.sort(
            key=lambda tid: (
                -effective_priority(self.runtimes[tid], self.tick, self.config.aging_per_tick),
                tid,
            )
        )
        for tid in ready_ids:
            rt = self.runtimes[tid]
            if not self.pool.acquire(tid, rt.spec.resources):
                # BUG 4: Head-of-line blocking! Breaks instead of scanning lower-priority
                # READY tasks that can fit in remaining cluster capacity.
                break
            rt.attempts += 1
            rt.remaining_ticks = rt.spec.duration_ticks
            if rt.start_tick is None:
                rt.start_tick = self.tick
            self._transition(tid, TaskState.RUNNING, f"attempt={rt.attempts}")

    def all_terminal(self) -> bool:
        return all(rt.state.is_terminal for rt in self.runtimes.values())

    def run(
        self,
        executor: TaskExecutor | None = None,
        *,
        on_tick: TickHook | None = None,
    ) -> SchedulerResult:
        """Run the DAG until all tasks reach terminal states or deadlock/timeout occurs."""
        exec_fn: TaskExecutor = executor or (lambda _tid, _attempt: True)

        while not self.all_terminal() and self.tick < self.config.max_ticks:
            if on_tick is not None:
                on_tick(self.tick, self)
            newly_terminal = self._complete_running_tasks(exec_fn)
            self._promote_retries()
            if newly_terminal:
                self._propagate_downstream(newly_terminal)
            self._dispatch_ready()

            if self.all_terminal():
                break

            has_active = any(
                rt.state in (TaskState.RUNNING, TaskState.RETRY_WAIT)
                for rt in self.runtimes.values()
            )
            if not has_active:
                if self.config.raise_on_deadlock:
                    stuck = {tid: rt.state.value for tid, rt in self.runtimes.items() if not rt.state.is_terminal}
                    raise SchedulerDeadlockError(f"scheduler deadlocked at tick {self.tick}: {stuck}")
                return SchedulerResult(
                    ticks_elapsed=self.tick,
                    completed=False,
                    deadlocked=True,
                    states={tid: rt.state for tid, rt in self.runtimes.items()},
                    runtimes=self.runtimes,
                    trace=tuple(self.trace),
                    leaked_resources=self.pool.allocated_totals(),
                )

            for rt in self.runtimes.values():
                if rt.state is TaskState.RUNNING:
                    rt.remaining_ticks -= 1
            self.tick += 1

        completed = self.all_terminal()
        return SchedulerResult(
            ticks_elapsed=self.tick,
            completed=completed,
            deadlocked=not completed,
            states={tid: rt.state for tid, rt in self.runtimes.items()},
            runtimes=self.runtimes,
            trace=tuple(self.trace),
            leaked_resources=self.pool.allocated_totals(),
        )
