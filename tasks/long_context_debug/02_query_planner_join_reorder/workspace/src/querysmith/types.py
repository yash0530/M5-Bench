"""Typed expression AST and SQL three-valued logic (3VL) evaluator."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping


class DataType(str, Enum):
    INT = "int"
    FLOAT = "float"
    STR = "str"
    BOOL = "bool"


class Expr:
    """Base class for scalar relational expressions."""


@dataclass(frozen=True)
class Col(Expr):
    name: str


@dataclass(frozen=True)
class Lit(Expr):
    value: Any


@dataclass(frozen=True)
class IsNull(Expr):
    expr: Expr
    negated: bool = False  # True -> IS NOT NULL


@dataclass(frozen=True)
class Coalesce(Expr):
    args: tuple[Expr, ...]


@dataclass(frozen=True)
class Not(Expr):
    expr: Expr


@dataclass(frozen=True)
class And(Expr):
    left: Expr
    right: Expr


@dataclass(frozen=True)
class Or(Expr):
    left: Expr
    right: Expr


@dataclass(frozen=True)
class BinOp(Expr):
    op: str  # "=", "!=", "<", "<=", ">", ">=", "+", "-", "*"
    left: Expr
    right: Expr


def expr_columns(expr: Expr) -> set[str]:
    """Collect all column names referenced in ``expr``."""
    if isinstance(expr, Col):
        return {expr.name}
    if isinstance(expr, Lit):
        return set()
    if isinstance(expr, (IsNull, Not)):
        return expr_columns(expr.expr)
    if isinstance(expr, Coalesce):
        out: set[str] = set()
        for a in expr.args:
            out |= expr_columns(a)
        return out
    if isinstance(expr, (And, Or, BinOp)):
        return expr_columns(expr.left) | expr_columns(expr.right)
    raise TypeError(f"unsupported expr node: {type(expr)!r}")


def split_conjuncts(expr: Expr | None) -> list[Expr]:
    """Flatten top-level ``And`` chains into a list of conjuncts."""
    if expr is None:
        return []
    if isinstance(expr, And):
        return split_conjuncts(expr.left) + split_conjuncts(expr.right)
    return [expr]


def combine_conjuncts(conjuncts: list[Expr] | tuple[Expr, ...]) -> Expr | None:
    """Combine a non-empty sequence of conjuncts with ``And``."""
    if not conjuncts:
        return None
    cur = conjuncts[0]
    for c in conjuncts[1:]:
        cur = And(cur, c)
    return cur


def eval_expr(expr: Expr, row: Mapping[str, Any]) -> Any:
    """Evaluate ``expr`` over ``row`` using strict SQL three-valued logic."""
    if isinstance(expr, Col):
        if expr.name not in row:
            raise KeyError(f"column {expr.name!r} missing from row keys {sorted(row)}")
        return row[expr.name]
    if isinstance(expr, Lit):
        return expr.value
    if isinstance(expr, IsNull):
        val = eval_expr(expr.expr, row)
        return (val is not None) if expr.negated else (val is None)
    if isinstance(expr, Coalesce):
        for a in expr.args:
            val = eval_expr(a, row)
            if val is not None:
                return val
        return None
    if isinstance(expr, Not):
        val = eval_expr(expr.expr, row)
        return None if val is None else (not bool(val))
    if isinstance(expr, And):
        lv = eval_expr(expr.left, row)
        if lv is False:
            return False
        rv = eval_expr(expr.right, row)
        if rv is False:
            return False
        if lv is True and rv is True:
            return True
        return None
    if isinstance(expr, Or):
        lv = eval_expr(expr.left, row)
        if lv is True:
            return True
        rv = eval_expr(expr.right, row)
        if rv is True:
            return True
        if lv is False and rv is False:
            return False
        return None
    if isinstance(expr, BinOp):
        lv = eval_expr(expr.left, row)
        rv = eval_expr(expr.right, row)
        if lv is None or rv is None:
            return None
        op = expr.op
        if op == "=":
            return lv == rv
        if op == "!=":
            return lv != rv
        if op == "<":
            return lv < rv
        if op == "<=":
            return lv <= rv
        if op == ">":
            return lv > rv
        if op == ">=":
            return lv >= rv
        if op == "+":
            return lv + rv
        if op == "-":
            return lv - rv
        if op == "*":
            return lv * rv
        raise ValueError(f"unsupported BinOp operator: {op!r}")
    raise TypeError(f"unsupported expr node: {type(expr)!r}")


def eval_predicate(expr: Expr | None, row: Mapping[str, Any]) -> bool:
    """Return True iff ``expr`` evaluates to strictly ``True`` under 3VL."""
    if expr is None:
        return True
    return eval_expr(expr, row) is True
