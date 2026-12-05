"""Public smoke tests for nfaregex (basic matching, quantifiers, and classes)."""

from nfaregex import compile_regex, fullmatch, match, search


def test_basic_patterns():
    assert fullmatch("ab+c", "abbbc") is True
    assert fullmatch("ab+c", "ac") is False
    assert fullmatch("(cat|dog)?s", "cats") is True
    assert fullmatch("(cat|dog)?s", "s") is True
    assert fullmatch("[a-z0-9]+", "abc123") is True


def test_match_and_search():
    p = compile_regex(r"\d+")
    assert p.match("123abc") is True
    assert p.match("abc123") is False
    assert p.search("abc123xyz") is True
    assert search("foo|bar", "xxbarzz") is True
