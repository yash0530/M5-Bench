"""Immutable specs and runtime models for DagFlow."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class TaskState(str, Enum):
    PENDING = "PENDING"
    READY = "READY"
    RUNNING = "RUNNING"
    RETRY_WAIT = "RETRY_WAIT"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    UPSTREAM_FAILED = "UPSTREAM_FAILED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"

    @property
    def is_terminal(self) -> bool:
        return self in (
            TaskState.SUCCEEDED,
            TaskState.FAILED,
            TaskState.UPSTREAM_FAILED,
            TaskState.SKIPPED,
            TaskState.CANCELLED,
        )


class TriggerRule(str, Enum):
    ALL_SUCCESS = "ALL_SUCCESS"
    ALL_DONE = "ALL_DONE"
    ONE_SUCCESS = "ONE_SUCCESS"
    NONE_FAILED = "NONE_FAILED"


class EdgeKind(str, Enum):
    DATA = "DATA"
    CONTROL = "CONTROL"
    FALLBACK = "FALLBACK"


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    duration_ticks: int = 1
    priority: int = 0
    max_retries: int = 0
    retry_backoff_ticks: int = 1
    resources: dict[str, int] = field(default_factory=dict)
    trigger_rule: TriggerRule = TriggerRule.ALL_SUCCESS

    def __post_init__(self) -> None:
        if not self.task_id:
            raise ValueError("task_id must be non-empty")
        if self.duration_ticks < 1:
            raise ValueError("duration_ticks must be >= 1")
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if self.retry_backoff_ticks < 0:
            raise ValueError("retry_backoff_ticks must be >= 0")
        for rname, qty in self.resources.items():
            if qty < 0:
                raise ValueError(f"negative resource request for {rname}: {qty}")


@dataclass(frozen=True)
class Edge:
    upstream: str
    downstream: str
    kind: EdgeKind = EdgeKind.DATA


@dataclass(frozen=True)
class SchedulerConfig:
    aging_per_tick: float = 0.5
    max_ticks: int = 500
    raise_on_deadlock: bool = True


@dataclass
class TaskRuntime:
    spec: TaskSpec
    state: TaskState = TaskState.PENDING
    attempts: int = 0
    remaining_ticks: int = 0
    ready_since_tick: int | None = None
    retry_ready_tick: int | None = None
    start_tick: int | None = None
    finish_tick: int | None = None


@dataclass(frozen=True)
class TraceEvent:
    tick: int
    task_id: str
    old_state: TaskState
    new_state: TaskState
    detail: str = ""


@dataclass(frozen=True)
class SchedulerResult:
    ticks_elapsed: int
    completed: bool
    deadlocked: bool
    states: dict[str, TaskState]
    runtimes: dict[str, TaskRuntime]
    trace: tuple[TraceEvent, ...]
    leaked_resources: dict[str, int]
