"""Predicate pushdown and projection pruning passes."""
from __future__ import annotations

from .catalog import Catalog
from .logical import (
    Aggregate,
    Filter,
    Join,
    JoinType,
    LogicalPlan,
    Project,
    Scan,
    Sort,
    output_columns,
)
from .types import (
    And,
    BinOp,
    Coalesce,
    Col,
    Expr,
    IsNull,
    Lit,
    Not,
    Or,
    combine_conjuncts,
    expr_columns,
    split_conjuncts,
)


def is_null_rejecting(expr: Expr, nullable_cols: set[str]) -> bool:
    """Return True iff setting every column in ``nullable_cols`` to NULL guarantees
    ``expr`` cannot evaluate to True for any values of remaining columns.
    """
    # Conservative 3-valued abstract interpretation over NULL-bound columns:
    # returns ("TRUE" | "FALSE" | "NULL" | "BOOL" | "ANY")
    def eval_abstract(node: Expr) -> str:
        if isinstance(node, Col):
            return "NULL" if node.name in nullable_cols else "ANY"
        if isinstance(node, Lit):
            if node.value is None:
                return "NULL"
            if node.value is True:
                return "TRUE"
            if node.value is False:
                return "FALSE"
            return "VAL"
        if isinstance(node, IsNull):
            inner = eval_abstract(node.expr)
            if inner == "NULL":
                return "FALSE" if node.negated else "TRUE"
            return "BOOL"
        if isinstance(node, Coalesce):
            seen_non_null = False
            for arg in node.args:
                st = eval_abstract(arg)
                if st == "NULL":
                    continue
                if st in ("TRUE", "FALSE", "VAL"):
                    return st
                seen_non_null = True
            return "ANY" if seen_non_null else "NULL"
        if isinstance(node, Not):
            inner = eval_abstract(node.expr)
            if inner == "NULL":
                return "NULL"
            if inner == "TRUE":
                return "FALSE"
            if inner == "FALSE":
                return "TRUE"
            return "BOOL"
        if isinstance(node, And):
            lv = eval_abstract(node.left)
            rv = eval_abstract(node.right)
            if lv == "FALSE" or rv == "FALSE":
                return "FALSE"
            if lv == "NULL" and rv == "NULL":
                return "NULL"
            if lv == "NULL" or rv == "NULL":
                return "FALSE_OR_NULL"
            if lv == "FALSE_OR_NULL" or rv == "FALSE_OR_NULL":
                return "FALSE_OR_NULL"
            return "BOOL"
        if isinstance(node, Or):
            lv = eval_abstract(node.left)
            rv = eval_abstract(node.right)
            if lv == "TRUE" or rv == "TRUE":
                return "TRUE"
            if lv in ("FALSE", "NULL", "FALSE_OR_NULL") and rv in ("FALSE", "NULL", "FALSE_OR_NULL"):
                return "FALSE_OR_NULL"
            return "BOOL"
        if isinstance(node, BinOp):
            lv = eval_abstract(node.left)
            rv = eval_abstract(node.right)
            if lv == "NULL" or rv == "NULL":
                return "NULL"
            return "ANY"
        return "ANY"

    res = eval_abstract(expr)
    return res in ("FALSE", "NULL", "FALSE_OR_NULL")


def _wrap_filter(child: LogicalPlan, conjuncts: list[Expr]) -> LogicalPlan:
    pred = combine_conjuncts(conjuncts)
    if pred is None:
        return child
    if isinstance(child, Filter):
        merged = combine_conjuncts(split_conjuncts(pred) + split_conjuncts(child.predicate))
        assert merged is not None
        return Filter(merged, child.child)
    return Filter(pred, child)


def _push_filter_through(pred: Expr, plan: LogicalPlan, catalog: Catalog) -> LogicalPlan:
    """Push ``pred`` as far down into ``plan`` as algebraically valid."""
    conjuncts = split_conjuncts(pred)
    if not conjuncts:
        return plan

    if isinstance(plan, Filter):
        combined = combine_conjuncts(conjuncts + split_conjuncts(plan.predicate))
        assert combined is not None
        return _push_filter_through(combined, plan.child, catalog)

    if isinstance(plan, Project):
        mapping = {name: expr for name, expr in plan.expressions}
        if all(isinstance(expr, Col) for expr in mapping.values()):
            # Pure column projection/rename: substitute and push below Project
            def subst(node: Expr) -> Expr:
                if isinstance(node, Col) and node.name in mapping:
                    return mapping[node.name]
                if isinstance(node, IsNull):
                    return IsNull(subst(node.expr), negated=node.negated)
                if isinstance(node, Not):
                    return Not(subst(node.expr))
                if isinstance(node, Coalesce):
                    return Coalesce(tuple(subst(a) for a in node.args))
                if isinstance(node, And):
                    return And(subst(node.left), subst(node.right))
                if isinstance(node, Or):
                    return Or(subst(node.left), subst(node.right))
                if isinstance(node, BinOp):
                    return BinOp(node.op, subst(node.left), subst(node.right))
                return node

            pushed_pred = combine_conjuncts([subst(c) for c in conjuncts])
            assert pushed_pred is not None
            return Project(plan.expressions, _push_filter_through(pushed_pred, plan.child, catalog))
        return Filter(pred, plan)

    if isinstance(plan, Sort):
        return Sort(plan.keys, _push_filter_through(pred, plan.child, catalog))

    if isinstance(plan, Join):
        lcols = set(output_columns(plan.left, catalog))
        rcols = (
            set(output_columns(plan.right, catalog))
            if plan.kind in (JoinType.INNER, JoinType.LEFT)
            else set()
        )

        left_push: list[Expr] = []
        right_push: list[Expr] = []
        on_extra: list[Expr] = []
        stay_above: list[Expr] = []
        kind = plan.kind

        for c in conjuncts:
            refs = expr_columns(c)
            if refs <= lcols:
                left_push.append(c)
            elif kind is JoinType.INNER and refs <= rcols:
                right_push.append(c)
            elif kind is JoinType.LEFT and refs <= rcols:
                # BUG: Converts LEFT -> INNER and pushes right-only predicate into R
                # without checking whether ``c`` is strictly null-rejecting on rcols!
                kind = JoinType.INNER
                right_push.append(c)
            elif kind is JoinType.INNER and refs <= (lcols | rcols):
                on_extra.append(c)
            else:
                stay_above.append(c)

        new_left = _push_filter_through(combine_conjuncts(left_push), plan.left, catalog) if left_push else plan.left
        new_right = _push_filter_through(combine_conjuncts(right_push), plan.right, catalog) if right_push else plan.right
        new_on = combine_conjuncts(split_conjuncts(plan.on) + on_extra)
        rebuilt: LogicalPlan = push_predicates(Join(kind, new_left, new_right, new_on), catalog)
        return _wrap_filter(rebuilt, stay_above)

    return _wrap_filter(plan, conjuncts)


def push_predicates(plan: LogicalPlan, catalog: Catalog) -> LogicalPlan:
    """Push selection predicates down through joins and projections."""
    if isinstance(plan, Scan):
        return plan

    if isinstance(plan, Filter):
        opt_child = push_predicates(plan.child, catalog)
        return _push_filter_through(plan.predicate, opt_child, catalog)

    if isinstance(plan, Project):
        return Project(plan.expressions, push_predicates(plan.child, catalog))

    if isinstance(plan, Sort):
        return Sort(plan.keys, push_predicates(plan.child, catalog))

    if isinstance(plan, Aggregate):
        return Aggregate(plan.group_by, plan.aggs, push_predicates(plan.child, catalog))

    if isinstance(plan, Join):
        left = push_predicates(plan.left, catalog)
        right = push_predicates(plan.right, catalog)
        lcols = set(output_columns(left, catalog))
        rcols = set(output_columns(right, catalog))

        on_conjuncts = split_conjuncts(plan.on)
        left_on: list[Expr] = []
        right_on: list[Expr] = []
        keep_on: list[Expr] = []

        for c in on_conjuncts:
            refs = expr_columns(c)
            if plan.kind is JoinType.INNER:
                if refs <= lcols:
                    left_on.append(c)
                elif refs <= rcols:
                    right_on.append(c)
                else:
                    keep_on.append(c)
            elif plan.kind is JoinType.LEFT:
                # BUG: Pushing L-only ON predicate into L filters out unmatched L rows!
                if refs <= lcols:
                    left_on.append(c)
                elif refs <= rcols:
                    right_on.append(c)
                else:
                    keep_on.append(c)
            else:
                if refs <= rcols:
                    right_on.append(c)
                else:
                    keep_on.append(c)

        if left_on:
            left = _push_filter_through(combine_conjuncts(left_on), left, catalog)
        if right_on:
            right = _push_filter_through(combine_conjuncts(right_on), right, catalog)
        return Join(plan.kind, left, right, combine_conjuncts(keep_on))

    raise TypeError(f"unsupported logical node: {type(plan)!r}")


def prune_projections(plan: LogicalPlan, catalog: Catalog, required: set[str] | None = None) -> LogicalPlan:
    """Prune unused Scan columns top-down while preserving columns needed by joins, filters, and outputs."""
    if required is None:
        required = set(output_columns(plan, catalog))

    if isinstance(plan, Scan):
        avail = output_columns(plan, catalog)
        kept = tuple(c for c in avail if c in required)
        if not kept:
            kept = (avail[0],)
        return Scan(plan.table, plan.alias, kept)

    if isinstance(plan, Filter):
        need = set(required) | expr_columns(plan.predicate)
        return Filter(plan.predicate, prune_projections(plan.child, catalog, need))

    if isinstance(plan, Sort):
        need = set(required) | {k for k, _ in plan.keys}
        return Sort(plan.keys, prune_projections(plan.child, catalog, need))

    if isinstance(plan, Project):
        need: set[str] = set()
        kept_exprs = []
        for name, expr in plan.expressions:
            if name in required:
                kept_exprs.append((name, expr))
                need |= expr_columns(expr)
        if not kept_exprs:
            kept_exprs = [plan.expressions[0]]
            need |= expr_columns(plan.expressions[0][1])
        return Project(tuple(kept_exprs), prune_projections(plan.child, catalog, need))

    if isinstance(plan, Aggregate):
        need = set(plan.group_by)
        for agg in plan.aggs:
            if agg.col is not None:
                need.add(agg.col)
        return Aggregate(plan.group_by, plan.aggs, prune_projections(plan.child, catalog, need))

    if isinstance(plan, Join):
        lcols = set(output_columns(plan.left, catalog))
        rcols = set(output_columns(plan.right, catalog))
        on_cols = expr_columns(plan.on) if plan.on is not None else set()
        l_need = (required & lcols) | (on_cols & lcols)
        r_need = (required & rcols) | (on_cols & rcols)
        if not l_need:
            l_need = {next(iter(lcols))}
        if not r_need:
            r_need = {next(iter(rcols))}
        return Join(
            plan.kind,
            prune_projections(plan.left, catalog, l_need),
            prune_projections(plan.right, catalog, r_need),
            plan.on,
        )

    raise TypeError(f"unsupported logical node: {type(plan)!r}")
