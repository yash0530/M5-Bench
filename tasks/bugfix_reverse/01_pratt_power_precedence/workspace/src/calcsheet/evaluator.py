"""Evaluate calcsheet ASTs."""
from __future__ import annotations

import math
from typing import Callable, Mapping

from .nodes import Binary, Call, Node, Num, Unary, Var
from .parser import parse


class EvalError(ValueError):
    pass


Number = int | float

FUNCTIONS: dict[str, Callable[..., Number]] = {
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "sqrt": math.sqrt,
}


def _binary(op: str, a: Number, b: Number) -> Number:
    try:
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "/":
            return a / b
        if op == "%":
            return a % b
        if op == "**":
            result = a ** b
            if isinstance(result, complex):
                raise EvalError("complex result")
            return result
    except ZeroDivisionError as exc:
        raise EvalError("division by zero") from exc
    except OverflowError as exc:
        raise EvalError("numeric overflow") from exc
    raise EvalError(f"unknown operator {op!r}")


def eval_node(node: Node, env: Mapping[str, Number] | None = None) -> Number:
    env = env or {}
    if isinstance(node, Num):
        return node.value
    if isinstance(node, Var):
        try:
            return env[node.name]
        except KeyError:
            raise EvalError(f"unknown variable {node.name!r}") from None
    if isinstance(node, Unary):
        value = eval_node(node.operand, env)
        return -value if node.op == "-" else +value
    if isinstance(node, Binary):
        return _binary(node.op, eval_node(node.left, env), eval_node(node.right, env))
    if isinstance(node, Call):
        fn = FUNCTIONS.get(node.func)
        if fn is None:
            raise EvalError(f"unknown function {node.func!r}")
        args = [eval_node(a, env) for a in node.args]
        try:
            return fn(*args)
        except (TypeError, ValueError) as exc:
            raise EvalError(f"{node.func}(): {exc}") from exc
    raise EvalError(f"not a calcsheet node: {node!r}")


def evaluate(src: str, env: Mapping[str, Number] | None = None) -> Number:
    """Parse and evaluate formula text."""
    return eval_node(parse(src), env)
