import pytest

from calcsheet import LexError, tokenize


def kinds(src):
    return [(t.kind, t.text) for t in tokenize(src)]


def test_numbers_and_exponents():
    assert kinds("1 2.5 .5 1e3 2.5E-2") == [
        ("NUM", "1"), ("NUM", "2.5"), ("NUM", ".5"), ("NUM", "1e3"), ("NUM", "2.5E-2"), ("EOF", ""),
    ]


def test_power_operator_is_single_token():
    assert kinds("a**b*c") == [
        ("IDENT", "a"), ("OP", "**"), ("IDENT", "b"), ("OP", "*"), ("IDENT", "c"), ("EOF", ""),
    ]


def test_calls_and_punctuation():
    assert [k for k, _ in kinds("max(a, 1)")] == ["IDENT", "LPAREN", "IDENT", "COMMA", "NUM", "RPAREN", "EOF"]


def test_rejects_unknown_characters():
    with pytest.raises(LexError) as exc:
        tokenize("a $ b")
    assert exc.value.pos == 2
