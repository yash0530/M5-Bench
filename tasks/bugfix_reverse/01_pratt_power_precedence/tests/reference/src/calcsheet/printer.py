"""Render an AST back to canonical formula text.

Formulas are persisted in this normalized form, so the printer must emit the
*minimal* parentheses required for ``parse(to_source(tree)) == tree``.
Precedence levels here mirror the binding powers in :mod:`calcsheet.parser`.
"""
from __future__ import annotations

from .nodes import Binary, Call, Node, Num, Unary, Var

_BINARY_PREC: dict[str, int] = {"+": 1, "-": 1, "*": 2, "/": 2, "%": 2, "**": 4}
_RIGHT_ASSOC: frozenset[str] = frozenset({"**"})
# Prefix operators sit between multiplicative operators and **.
_UNARY_PREC = 3
_ATOM_PREC = 100


def _prec(node: Node) -> int:
    if isinstance(node, Binary):
        return _BINARY_PREC[node.op]
    if isinstance(node, Unary):
        return _UNARY_PREC
    return _ATOM_PREC


def _fmt_num(value: int | float) -> str:
    if isinstance(value, bool):  # pragma: no cover - defensive
        raise TypeError("booleans are not numbers in calcsheet")
    return repr(value)


def _wrap(text: str) -> str:
    return f"({text})"


def to_source(node: Node) -> str:
    if isinstance(node, Num):
        return _fmt_num(node.value)
    if isinstance(node, Var):
        return node.name
    if isinstance(node, Call):
        return f"{node.func}({', '.join(to_source(a) for a in node.args)})"
    if isinstance(node, Unary):
        inner = to_source(node.operand)
        if _prec(node.operand) < _UNARY_PREC:
            inner = _wrap(inner)
        return f"{node.op}{inner}"
    if isinstance(node, Binary):
        prec = _BINARY_PREC[node.op]
        right_assoc = node.op in _RIGHT_ASSOC
        left, right = to_source(node.left), to_source(node.right)
        lp, rp = _prec(node.left), _prec(node.right)
        if lp < prec or (lp == prec and right_assoc):
            left = _wrap(left)
        if rp < prec or (rp == prec and not right_assoc):
            right = _wrap(right)
        return f"{left} {node.op} {right}"
    raise TypeError(f"not a calcsheet node: {node!r}")
