"""Scheduler performance and utilization metrics."""
from __future__ import annotations

from dataclasses import dataclass

from .models import SchedulerResult, TaskState


@dataclass(frozen=True)
class RunMetrics:
    makespan_ticks: int
    succeeded_count: int
    failed_count: int
    upstream_failed_count: int
    cancelled_count: int
    total_retries: int
    mean_queue_wait_ticks: float


def compute_run_metrics(result: SchedulerResult) -> RunMetrics:
    succeeded = sum(1 for s in result.states.values() if s is TaskState.SUCCEEDED)
    failed = sum(1 for s in result.states.values() if s is TaskState.FAILED)
    up_failed = sum(1 for s in result.states.values() if s is TaskState.UPSTREAM_FAILED)
    cancelled = sum(1 for s in result.states.values() if s is TaskState.CANCELLED)
    total_retries = sum(max(0, rt.attempts - 1) for rt in result.runtimes.values())

    waits: list[int] = []
    for rt in result.runtimes.values():
        if rt.ready_since_tick is not None and rt.start_tick is not None:
            waits.append(max(0, rt.start_tick - rt.ready_since_tick))
    mean_wait = (sum(waits) / len(waits)) if waits else 0.0

    return RunMetrics(
        makespan_ticks=result.ticks_elapsed,
        succeeded_count=succeeded,
        failed_count=failed,
        upstream_failed_count=up_failed,
        cancelled_count=cancelled,
        total_retries=total_retries,
        mean_queue_wait_ticks=mean_wait,
    )
