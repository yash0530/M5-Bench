import pytest

from calcsheet import parse, to_source


@pytest.mark.parametrize(
    "src, canonical",
    [
        ("1+2*3", "1 + 2 * 3"),
        ("(1+2)*3", "(1 + 2) * 3"),
        ("1-(2-3)", "1 - (2 - 3)"),
        ("(1-2)-3", "1 - 2 - 3"),
        ("a/(b*c)", "a / (b * c)"),
        ("-a*b", "-a * b"),
        ("-(a+b)", "-(a + b)"),
        ("max(a,(b))", "max(a, b)"),
        ("x**2", "x ** 2"),
        ("2.5*x", "2.5 * x"),
    ],
)
def test_canonical_text(src, canonical):
    assert to_source(parse(src)) == canonical


CORPUS = [
    "base * (1 + markup) ** years - discount",
    "round(price * qty, 2) + shipping",
    "max(0, total - credit) / installments",
    "a % b * c",
    "-(-a)",
    "(a - b) - (c - d)",
]


@pytest.mark.parametrize("src", CORPUS)
def test_round_trip(src):
    tree = parse(src)
    assert parse(to_source(tree)) == tree
