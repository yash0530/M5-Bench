"""Domain exceptions for DagFlow."""
from __future__ import annotations


class DagFlowError(Exception):
    """Base error for all DagFlow operations."""


class CycleDetectedError(DagFlowError):
    """Raised when a workflow DAG contains or would form a cycle."""


class UnknownTaskError(DagFlowError):
    """Raised when referencing an unknown task ID."""


class DuplicateTaskError(DagFlowError):
    """Raised when registering a duplicate task ID."""


class ResourceCapacityError(DagFlowError):
    """Raised when a task requests more resources than cluster maximum capacity."""


class SchedulerDeadlockError(DagFlowError):
    """Raised when the scheduler stalls with non-terminal tasks and no runnable progress."""
