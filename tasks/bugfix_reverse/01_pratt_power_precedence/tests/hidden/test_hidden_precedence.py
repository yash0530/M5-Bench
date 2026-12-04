"""Hidden ground truth for calcsheet #412 (never shipped to the agent)."""
import math
import random

import pytest

from calcsheet import Binary, Call, EvalError, Num, Unary, Var, evaluate, parse, to_source


# ----------------------------------------------------------------- exact cases
@pytest.mark.parametrize(
    "src",
    [
        "-2 ** 2", "2 ** 3 ** 2", "2 ** -1", "2 ** -3 ** 2", "-2 ** -2", "- - 2 ** 2",
        "2 * -3 ** 2", "-2 * 3", "-3 % 5", "(-2) ** 2", "(2 ** 3) ** 2", "+2 ** 2",
        "-2 ** 2 * 3", "1 - -2 ** 2", "3 ** 2 ** 0 ** 1", "-(2) ** 2", "2 ** +3 ** -1 * 4",
    ],
)
def test_evaluates_like_python(src):
    assert evaluate(src) == eval(src)


def test_tree_shapes():
    assert parse("-2 ** 2") == Unary("-", Binary("**", Num(2), Num(2)))
    assert parse("2 ** 3 ** 2") == Binary("**", Num(2), Binary("**", Num(3), Num(2)))
    assert parse("2 ** -x") == Binary("**", Num(2), Unary("-", Var("x")))
    assert parse("-a * b") == Binary("*", Unary("-", Var("a")), Var("b"))
    assert parse("-a ** b ** c") == Unary("-", Binary("**", Var("a"), Binary("**", Var("b"), Var("c"))))


@pytest.mark.parametrize(
    "src",
    [
        "-2 ** 2", "(-2) ** 2", "2 ** 3 ** 2", "(2 ** 3) ** 2", "-(2 * 3)", "-2 * 3",
        "-x ** 2", "(-x) ** y ** z", "a ** b * c", "a * b ** c", "(a * b) ** c",
        "--x", "-x ** 2 * 3", "max(-a ** 2, 2 ** b ** c)", "a - -b", "a * -b ** 2",
    ],
)
def test_canonical_text_is_minimal(src):
    assert to_source(parse(src)) == src


def test_existing_behaviour_preserved():
    assert to_source(parse("(1-2)-3")) == "1 - 2 - 3"
    assert to_source(parse("1-(2-3)")) == "1 - (2 - 3)"
    assert to_source(parse("-(a+b)")) == "-(a + b)"
    assert evaluate("base * (1 + markup) ** 2", {"base": 100, "markup": 0.5}) == 225.0
    assert evaluate("-7 % 3") == 2


# ---------------------------------------------------------- round-trip fuzzing
_OPS = ["+", "-", "*", "/", "%", "**"]


def _rand_tree(rng: random.Random, depth: int):
    if depth <= 0 or rng.random() < 0.25:
        return rng.choice([Num(rng.randint(0, 9)), Var(rng.choice("abcxyz")), Num(2.5)])
    r = rng.random()
    if r < 0.2:
        return Unary(rng.choice("+-"), _rand_tree(rng, depth - 1))
    if r < 0.27:
        return Call(rng.choice(["max", "min"]), (_rand_tree(rng, depth - 1), _rand_tree(rng, depth - 1)))
    return Binary(rng.choice(_OPS), _rand_tree(rng, depth - 1), _rand_tree(rng, depth - 1))


def test_round_trip_fuzz():
    rng = random.Random(412)
    for _ in range(3000):
        tree = _rand_tree(rng, 5)
        text = to_source(tree)
        assert parse(text) == tree, text


# ------------------------------------------- differential fuzzing vs. Python
def _small(rng):
    return Num(rng.randint(0, 4))


def _exp_tree(rng, depth):
    """Bounded exponent: non-negative literal, -literal, or a short ** chain."""
    r = rng.random()
    if r < 0.4 or depth <= 0:
        return _small(rng)
    if r < 0.7:
        return Unary("-", _small(rng))
    return Binary("**", Num(rng.randint(0, 2)), Num(rng.randint(0, 2)))


def _num_tree(rng, depth):
    if depth <= 0 or rng.random() < 0.2:
        return _small(rng)
    r = rng.random()
    if r < 0.2:
        return Unary(rng.choice("+-"), _num_tree(rng, depth - 1))
    if r < 0.45:
        return Binary("**", _num_tree(rng, min(depth - 1, 2)), _exp_tree(rng, 1))
    return Binary(rng.choice(["+", "-", "*", "/", "%"]), _num_tree(rng, depth - 1), _num_tree(rng, depth - 1))


def _same(a, b):
    if isinstance(a, float) or isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-300) or (a == b)
    return a == b


def _flat_text(rng):
    """Paren-free text such as ``2 ** -3 ** 2 * 4 - -1``: precedence decides everything."""
    parts = []
    power_run = 0
    for i in range(rng.randint(1, 6)):
        if i:
            op = rng.choice(_OPS if power_run < 2 else _OPS[:-1])
            power_run = power_run + 1 if op == "**" else 0
            parts.append(f" {op} ")
        parts.append(rng.choice(["", "", "-", "+", "- -"]) + str(rng.randint(0, 3)))
    return "".join(parts)


def _check(src):
    try:
        expected = eval(src)
    except (ZeroDivisionError, OverflowError):
        return False
    if isinstance(expected, complex):
        return False
    try:
        got = evaluate(src)
    except EvalError:
        pytest.fail(f"calcsheet raised for {src!r}; python gave {expected!r}")
    assert _same(got, expected), (src, got, expected)
    return True


def test_differential_against_python_eval_canonical_text():
    rng = random.Random(9001)
    checked = sum(_check(to_source(_num_tree(rng, 4))) for _ in range(3000))
    assert checked > 2000


def test_differential_against_python_eval_paren_free_text():
    rng = random.Random(77)
    checked = sum(_check(_flat_text(rng)) for _ in range(3000))
    assert checked > 2000
