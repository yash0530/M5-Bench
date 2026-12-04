import math

import pytest

from calcsheet import EvalError, evaluate


@pytest.mark.parametrize(
    "src, expected",
    [
        ("1 + 2 * 3", 7),
        ("(1 + 2) * 3", 9),
        ("7 % 3", 1),
        ("-7 % 3", 2),
        ("10 / 4", 2.5),
        ("2 ** 10", 1024),
        ("-3 * 2", -6),
        ("max(1, 5, 3)", 5),
        ("round(2.675, 2)", round(2.675, 2)),
    ],
)
def test_arithmetic(src, expected):
    assert evaluate(src) == expected


def test_variables():
    assert evaluate("base * (1 + markup) ** 2", {"base": 100, "markup": 0.5}) == 225.0


def test_sqrt():
    assert math.isclose(evaluate("sqrt(2)"), math.sqrt(2))


@pytest.mark.parametrize("src", ["1 / 0", "nope + 1", "nofunc(1)", "sqrt(-1)"])
def test_errors(src):
    with pytest.raises(EvalError):
        evaluate(src)
