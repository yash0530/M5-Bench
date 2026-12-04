"""Logical relational algebra nodes and schema inference."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .catalog import Catalog
from .errors import SchemaError
from .types import Expr


class JoinType(str, Enum):
    INNER = "INNER"
    LEFT = "LEFT"
    SEMI = "SEMI"
    ANTI = "ANTI"


class AggFunc(str, Enum):
    COUNT = "COUNT"
    SUM = "SUM"
    MIN = "MIN"
    MAX = "MAX"


@dataclass(frozen=True)
class AggSpec:
    func: AggFunc
    col: str | None  # None allowed for COUNT(*)
    alias: str


class LogicalPlan:
    """Base class for immutable logical query plan nodes."""


@dataclass(frozen=True)
class Scan(LogicalPlan):
    table: str
    alias: str | None = None
    columns: tuple[str, ...] | None = None  # qualified column names when pruned

    @property
    def qualifier(self) -> str:
        return self.alias or self.table


@dataclass(frozen=True)
class Filter(LogicalPlan):
    predicate: Expr
    child: LogicalPlan


@dataclass(frozen=True)
class Project(LogicalPlan):
    expressions: tuple[tuple[str, Expr], ...]  # (output_name, expr)
    child: LogicalPlan


@dataclass(frozen=True)
class Join(LogicalPlan):
    kind: JoinType
    left: LogicalPlan
    right: LogicalPlan
    on: Expr | None


@dataclass(frozen=True)
class Aggregate(LogicalPlan):
    group_by: tuple[str, ...]
    aggs: tuple[AggSpec, ...]
    child: LogicalPlan


@dataclass(frozen=True)
class Sort(LogicalPlan):
    keys: tuple[tuple[str, bool], ...]  # (col, ascending)
    child: LogicalPlan


def output_columns(plan: LogicalPlan, catalog: Catalog) -> tuple[str, ...]:
    """Determine exact ordered output column names for ``plan``."""
    if isinstance(plan, Scan):
        if plan.columns is not None:
            return plan.columns
        return catalog.table(plan.table).qualified_columns(plan.alias)
    if isinstance(plan, (Filter, Sort)):
        return output_columns(plan.child, catalog)
    if isinstance(plan, Project):
        return tuple(name for name, _ in plan.expressions)
    if isinstance(plan, Join):
        lcols = output_columns(plan.left, catalog)
        if plan.kind in (JoinType.SEMI, JoinType.ANTI):
            return lcols
        rcols = output_columns(plan.right, catalog)
        overlap = set(lcols) & set(rcols)
        if overlap:
            raise SchemaError(f"ambiguous join output columns: {sorted(overlap)}")
        return lcols + rcols
    if isinstance(plan, Aggregate):
        return tuple(plan.group_by) + tuple(a.alias for a in plan.aggs)
    raise TypeError(f"unsupported logical node: {type(plan)!r}")
