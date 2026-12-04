"""In-memory reference logical executor and physical plan executor."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .errors import ExecutionError
from .logical import (
    AggFunc,
    AggSpec,
    Aggregate,
    Filter,
    Join,
    JoinType,
    LogicalPlan,
    Project,
    Scan,
    Sort,
)
from .physical import (
    HashAggregate,
    HashJoin,
    NestedLoopJoin,
    PhysicalFilter,
    PhysicalPlan,
    PhysicalProject,
    PhysicalSort,
    SeqScan,
)
from .types import eval_expr, eval_predicate

Row = dict[str, Any]
Tables = Mapping[str, Sequence[Mapping[str, Any]]]


def _qualify_row(row: Mapping[str, Any], qualifier: str, columns: tuple[str, ...] | None) -> Row:
    out: Row = {}
    for k, v in row.items():
        qk = k if "." in k else f"{qualifier}.{k}"
        if columns is None or qk in columns:
            out[qk] = v
    return out


def _apply_aggregate(rows: list[Row], group_by: tuple[str, ...], aggs: tuple[AggSpec, ...]) -> list[Row]:
    groups: dict[tuple[Any, ...], list[Row]] = {}
    if not rows and not group_by:
        groups[()] = []
    for r in rows:
        key = tuple(r[g] for g in group_by)
        groups.setdefault(key, []).append(r)

    out: list[Row] = []
    for key, bucket in groups.items():
        rec: Row = {g: val for g, val in zip(group_by, key)}
        for agg in aggs:
            if agg.func is AggFunc.COUNT:
                if agg.col is None:
                    rec[agg.alias] = len(bucket)
                else:
                    rec[agg.alias] = sum(1 for r in bucket if r[agg.col] is not None)
            elif agg.func is AggFunc.SUM:
                assert agg.col is not None
                vals = [r[agg.col] for r in bucket if r[agg.col] is not None]
                rec[agg.alias] = sum(vals) if vals else None
            elif agg.func is AggFunc.MIN:
                assert agg.col is not None
                vals = [r[agg.col] for r in bucket if r[agg.col] is not None]
                rec[agg.alias] = min(vals) if vals else None
            elif agg.func is AggFunc.MAX:
                assert agg.col is not None
                vals = [r[agg.col] for r in bucket if r[agg.col] is not None]
                rec[agg.alias] = max(vals) if vals else None
            else:
                raise ExecutionError(f"unsupported aggregate {agg.func}")
        out.append(rec)
    return out


def _apply_sort(rows: list[Row], keys: tuple[tuple[str, bool], ...]) -> list[Row]:
    res = list(rows)
    for col, asc in reversed(keys):
        res.sort(key=lambda r: (r[col] is None, r[col] if r[col] is not None else 0), reverse=not asc)
    return res


def _nested_loop_join(
    kind: JoinType,
    left_rows: list[Row],
    right_rows: list[Row],
    on: Any,
    right_columns: tuple[str, ...],
) -> list[Row]:
    out: list[Row] = []
    null_right = {c: None for c in right_columns}
    for lr in left_rows:
        matched = False
        for rr in right_rows:
            merged = {**lr, **rr}
            if eval_predicate(on, merged):
                matched = True
                if kind in (JoinType.INNER, JoinType.LEFT):
                    out.append(merged)
                elif kind is JoinType.SEMI:
                    out.append(dict(lr))
                    break
                elif kind is JoinType.ANTI:
                    break
        if not matched:
            if kind is JoinType.LEFT:
                out.append({**lr, **null_right})
            elif kind is JoinType.ANTI:
                out.append(dict(lr))
    return out


def execute_logical(plan: LogicalPlan, tables: Tables) -> list[Row]:
    """Reference compositional evaluator for LogicalPlan under strict SQL 3VL."""
    if isinstance(plan, Scan):
        if plan.table not in tables:
            raise ExecutionError(f"missing table data for {plan.table!r}")
        return [_qualify_row(r, plan.qualifier, plan.columns) for r in tables[plan.table]]

    if isinstance(plan, Filter):
        return [r for r in execute_logical(plan.child, tables) if eval_predicate(plan.predicate, r)]

    if isinstance(plan, Project):
        rows = execute_logical(plan.child, tables)
        return [{name: eval_expr(expr, r) for name, expr in plan.expressions} for r in rows]

    if isinstance(plan, Aggregate):
        return _apply_aggregate(execute_logical(plan.child, tables), plan.group_by, plan.aggs)

    if isinstance(plan, Sort):
        return _apply_sort(execute_logical(plan.child, tables), plan.keys)

    if isinstance(plan, Join):
        lrows = execute_logical(plan.left, tables)
        rrows = execute_logical(plan.right, tables)
        if rrows:
            rcols = tuple(rrows[0].keys())
        else:
            # Infer empty right columns recursively if right returned 0 rows
            rcols = _infer_scan_cols(plan.right, tables)
        return _nested_loop_join(plan.kind, lrows, rrows, plan.on, rcols)

    raise TypeError(f"unsupported logical node: {type(plan)!r}")


def _infer_scan_cols(plan: LogicalPlan, tables: Tables) -> tuple[str, ...]:
    if isinstance(plan, Scan):
        if plan.columns is not None:
            return plan.columns
        rows = tables.get(plan.table, [])
        if rows:
            return tuple(k if "." in k else f"{plan.qualifier}.{k}" for k in rows[0].keys())
        return ()
    if isinstance(plan, (Filter, Sort)):
        return _infer_scan_cols(plan.child, tables)
    if isinstance(plan, Project):
        return tuple(name for name, _ in plan.expressions)
    if isinstance(plan, Aggregate):
        return tuple(plan.group_by) + tuple(a.alias for a in plan.aggs)
    if isinstance(plan, Join):
        lc = _infer_scan_cols(plan.left, tables)
        if plan.kind in (JoinType.SEMI, JoinType.ANTI):
            return lc
        return lc + _infer_scan_cols(plan.right, tables)
    return ()


def execute_physical(plan: PhysicalPlan, tables: Tables) -> list[Row]:
    """Execute a PhysicalPlan against in-memory ``tables``."""
    if isinstance(plan, SeqScan):
        if plan.table not in tables:
            raise ExecutionError(f"missing table data for {plan.table!r}")
        qual = plan.alias or plan.table
        return [_qualify_row(r, qual, plan.columns) for r in tables[plan.table]]

    if isinstance(plan, PhysicalFilter):
        return [r for r in execute_physical(plan.child, tables) if eval_predicate(plan.predicate, r)]

    if isinstance(plan, PhysicalProject):
        rows = execute_physical(plan.child, tables)
        return [{name: eval_expr(expr, r) for name, expr in plan.expressions} for r in rows]

    if isinstance(plan, HashAggregate):
        return _apply_aggregate(execute_physical(plan.child, tables), plan.group_by, plan.aggs)

    if isinstance(plan, PhysicalSort):
        return _apply_sort(execute_physical(plan.child, tables), plan.keys)

    if isinstance(plan, NestedLoopJoin):
        lrows = execute_physical(plan.left, tables)
        rrows = execute_physical(plan.right, tables)
        return _nested_loop_join(plan.kind, lrows, rrows, plan.on, plan.right_columns)

    if isinstance(plan, HashJoin):
        lrows = execute_physical(plan.left, tables)
        rrows = execute_physical(plan.right, tables)
        buckets: dict[tuple[Any, ...], list[Row]] = {}
        # BUG: Indexes None keys directly into the hash table, treating NULL = NULL as equal!
        for rr in rrows:
            rkey = tuple(rr[k] for k in plan.right_keys)
            buckets.setdefault(rkey, []).append(rr)

        out: list[Row] = []
        null_right = {c: None for c in plan.right_columns}
        for lr in lrows:
            lkey = tuple(lr[k] for k in plan.left_keys)
            candidates = buckets.get(lkey, [])
            matched = False
            for rr in candidates:
                merged = {**lr, **rr}
                if eval_predicate(plan.residual, merged):
                    matched = True
                    if plan.kind in (JoinType.INNER, JoinType.LEFT):
                        out.append(merged)
                    elif plan.kind is JoinType.SEMI:
                        out.append(dict(lr))
                        break
                    elif plan.kind is JoinType.ANTI:
                        break
            if not matched:
                if plan.kind is JoinType.LEFT:
                    out.append({**lr, **null_right})
                elif plan.kind is JoinType.ANTI:
                    out.append(dict(lr))
        return out

    raise TypeError(f"unsupported physical node: {type(plan)!r}")
