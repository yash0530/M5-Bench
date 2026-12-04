"""Scheduling policies: trigger rules, aged priority, and retry backoff."""
from __future__ import annotations

from enum import Enum
from typing import Sequence

from .models import TaskRuntime, TaskState, TriggerRule


class TriggerDecision(str, Enum):
    WAIT = "WAIT"
    RUN = "RUN"
    UPSTREAM_FAIL = "UPSTREAM_FAIL"


_FAIL_STATES = frozenset({TaskState.FAILED, TaskState.UPSTREAM_FAILED, TaskState.CANCELLED})
_NON_SUCCESS_TERMINAL = frozenset(
    {TaskState.FAILED, TaskState.UPSTREAM_FAILED, TaskState.CANCELLED, TaskState.SKIPPED}
)


def evaluate_trigger(rule: TriggerRule, upstream_states: Sequence[TaskState]) -> TriggerDecision:
    """Evaluate whether a PENDING task should RUN, WAIT, or fail as UPSTREAM_FAILED."""
    if not upstream_states:
        return TriggerDecision.RUN

    if rule is TriggerRule.ALL_SUCCESS:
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
        return TriggerDecision.WAIT

    raise ValueError(f"unsupported TriggerRule: {rule!r}")


def effective_priority(runtime: TaskRuntime, current_tick: int, aging_per_tick: float) -> float:
    """Compute effective scheduling priority including anti-starvation aging."""
    wait_ticks = 0
    if runtime.ready_since_tick is not None:
        wait_ticks = max(0, current_tick - runtime.ready_since_tick)
    return float(runtime.spec.priority) + wait_ticks * aging_per_tick


def compute_retry_delay(backoff_ticks: int, attempt_number: int) -> int:
    """Deterministic exponential retry delay ``backoff_ticks * 2**(attempt_number - 1)``."""
    if backoff_ticks <= 0:
        return 0
    shift = max(0, attempt_number - 1)
    return int(backoff_ticks * (1 << min(shift, 10)))
