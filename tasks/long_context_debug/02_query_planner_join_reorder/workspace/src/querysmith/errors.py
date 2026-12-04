"""Domain exceptions for QuerySmith."""
from __future__ import annotations


class QuerySmithError(Exception):
    """Base error for QuerySmith planner and executor."""


class SchemaError(QuerySmithError):
    """Raised when a query references an unknown table or column."""


class PlanningError(QuerySmithError):
    """Raised when optimization or physical plan lowering fails."""


class ExecutionError(QuerySmithError):
    """Raised on invalid runtime evaluation or type errors."""
