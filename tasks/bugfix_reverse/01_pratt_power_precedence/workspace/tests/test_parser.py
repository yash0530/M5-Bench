import pytest

from calcsheet import Binary, Call, Num, ParseError, Unary, Var, parse


def test_additive_is_left_associative():
    assert parse("1 - 2 - 3") == Binary("-", Binary("-", Num(1), Num(2)), Num(3))


def test_multiplicative_binds_tighter_than_additive():
    assert parse("1 + 2 * 3") == Binary("+", Num(1), Binary("*", Num(2), Num(3)))


def test_parentheses_override_precedence():
    assert parse("(1 + 2) * 3") == Binary("*", Binary("+", Num(1), Num(2)), Num(3))


def test_unary_minus_on_product():
    assert parse("-a * b") == Binary("*", Unary("-", Var("a")), Var("b"))


def test_simple_power():
    assert parse("x ** 2") == Binary("**", Var("x"), Num(2))


def test_calls():
    assert parse("max(a, b + 1)") == Call("max", (Var("a"), Binary("+", Var("b"), Num(1))))
    assert parse("f()") == Call("f", ())


def test_float_literals():
    assert parse("2.5") == Num(2.5)
    assert parse("1e3") == Num(1000.0)


@pytest.mark.parametrize("src", ["", "1 +", "(1", "max(1,", "1 2"])
def test_syntax_errors(src):
    with pytest.raises(ParseError):
        parse(src)
