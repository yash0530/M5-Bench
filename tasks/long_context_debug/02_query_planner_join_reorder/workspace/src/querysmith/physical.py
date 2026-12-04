"""Physical execution plan operators."""
from __future__ import annotations

from dataclasses import dataclass

from .logical import AggSpec, JoinType
from .types import Expr


class PhysicalPlan:
    """Base class for immutable physical plan nodes."""


@dataclass(frozen=True)
class SeqScan(PhysicalPlan):
    table: str
    alias: str | None
    columns: tuple[str, ...]
    estimated_rows: float = 0.0
    estimated_cost: float = 0.0


@dataclass(frozen=True)
class PhysicalFilter(PhysicalPlan):
    predicate: Expr
    child: PhysicalPlan
    estimated_rows: float = 0.0
    estimated_cost: float = 0.0


@dataclass(frozen=True)
class PhysicalProject(PhysicalPlan):
    expressions: tuple[tuple[str, Expr], ...]
    child: PhysicalPlan
    estimated_rows: float = 0.0
    estimated_cost: float = 0.0


@dataclass(frozen=True)
class HashJoin(PhysicalPlan):
    kind: JoinType
    left: PhysicalPlan
    right: PhysicalPlan
    left_keys: tuple[str, ...]
    right_keys: tuple[str, ...]
    residual: Expr | None
    right_columns: tuple[str, ...]
    estimated_rows: float = 0.0
    estimated_cost: float = 0.0


@dataclass(frozen=True)
class NestedLoopJoin(PhysicalPlan):
    kind: JoinType
    left: PhysicalPlan
    right: PhysicalPlan
    on: Expr | None
    right_columns: tuple[str, ...]
    estimated_rows: float = 0.0
    estimated_cost: float = 0.0


@dataclass(frozen=True)
class HashAggregate(PhysicalPlan):
    group_by: tuple[str, ...]
    aggs: tuple[AggSpec, ...]
    child: PhysicalPlan
    estimated_rows: float = 0.0
    estimated_cost: float = 0.0


@dataclass(frozen=True)
class PhysicalSort(PhysicalPlan):
    keys: tuple[tuple[str, bool], ...]
    child: PhysicalPlan
    estimated_rows: float = 0.0
    estimated_cost: float = 0.0
