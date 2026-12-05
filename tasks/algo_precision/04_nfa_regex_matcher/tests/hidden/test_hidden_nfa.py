"""Hidden correctness, differential, edge-case, and ReDoS complexity tests for nfaregex."""

import random
import re
import time

import pytest

from nfaregex import RegexSyntaxError, compile_regex, fullmatch, match, search


def test_syntax_errors():
    bad = [
        "(",
        ")",
        "(a|b",
        "a|b)",
        "*a",
        "+a",
        "?a",
        "a**",
        "a+?",
        "a?*",
        "^*",
        "$+",
        "a|*",
        "[a-z",
        "[z-a]",
        "[]",
        "[^]",
        "[\\d-z]",
        "[a-\\w]",
        "abc\\",
        "[abc\\",
    ]
    for pat in bad:
        with pytest.raises(RegexSyntaxError):
            compile_regex(pat)


def test_empty_and_anchors_and_escapes():
    assert fullmatch("", "") is True
    assert fullmatch("", "a") is False
    assert search("", "abc") is True
    assert fullmatch("^$", "") is True
    assert fullmatch("^$", "a") is False
    assert search("^abc", "abcxyz") is True
    assert search("^abc", "xabc") is False
    assert search("xyz$", "abcxyz") is True
    assert search("xyz$", "xyza") is False
    assert search("(^foo|bar$)", "xxbar") is True
    assert search("(^foo|bar$)", "fooxx") is True
    assert search("(^foo|bar$)", "xfoox") is False
    assert fullmatch(r"\^\$\.\*\+\?\|\(\)\[\]\\\-", r"^$.*+?|()[]\-") is True


def test_char_classes_and_dot_vs_newline():
    assert fullmatch(".", "a") is True
    assert fullmatch(".", "\n") is False
    assert fullmatch("[^a]", "\n") is True
    assert fullmatch(r"[]a]+", "]a]]") is True
    assert fullmatch(r"[^]a]+", "xyz") is True
    assert fullmatch(r"[^]a]+", "x]y") is False
    assert fullmatch(r"[a-z^]+", "az^") is True
    assert fullmatch(r"[-a]+", "-a-") is True
    assert fullmatch(r"[a-]+", "a-a") is True
    assert fullmatch(r"[\d\s\w]+", "9 \t_Z") is True
    assert fullmatch(r"(a*)*b", "aaab") is True
    assert fullmatch(r"(a|)*", "aaaa") is True


def test_differential_against_stdlib_re():
    rng = random.Random(202604)
    atoms = ["a", "b", "c", ".", "[ab]", "[^a]", "[a-c^]", r"\d", "(a|b)", "(a|)", r"\."]
    quants = ["", "", "", "*", "+", "?"]
    for _ in range(250):
        parts = []
        for _ in range(rng.randint(1, 5)):
            parts.append(rng.choice(atoms) + rng.choice(quants))
        pat = "".join(parts)
        if rng.random() < 0.25:
            pat = f"{pat}|{rng.choice(atoms)}"
        if rng.random() < 0.15:
            pat = "^" + pat
        if rng.random() < 0.15:
            pat = pat + "$"

        nfa_p = compile_regex(pat)
        re_p = re.compile(pat.replace("$", r"\Z"))
        for _ in range(12):
            s = "".join(rng.choice("abc01\n^.") for _ in range(rng.randint(0, 7)))
            assert nfa_p.fullmatch(s) == (re_p.fullmatch(s) is not None), (pat, s)
            assert nfa_p.match(s) == (re_p.match(s) is not None), (pat, s)
            assert nfa_p.search(s) == (re_p.search(s) is not None), (pat, s)


def test_redos_linear_time_complexity_gate():
    # Fast-fail gate on k=22 (exponential backtracking blows past 0.05s)
    p1 = compile_regex("(a+)+b")
    t0 = time.perf_counter()
    assert p1.fullmatch("a" * 22 + "c") is False
    assert p1.search("a" * 22 + "c") is False
    dt_small = time.perf_counter() - t0
    assert dt_small < 0.05, f"exponential backtracking detected at k=22: {dt_small:.3f}s"

    # Large ReDoS workloads (impossible for backtracking re)
    cases = [
        ("(a+)+b", "a" * 5000 + "c", False),
        ("(a+)+b", "a" * 5000 + "b", True),
        ("(a|a)+b", "a" * 4000 + "c", False),
        ("([a-z]+)+!", "x" * 4000 + "?", False),
        ("((a?)*)+b", "a" * 3000 + "c", False),
        ("(a|aa)*b", "a" * 4000 + "c", False),
    ]
    t1 = time.perf_counter()
    for pat, txt, exp in cases:
        cp = compile_regex(pat)
        assert cp.fullmatch(txt) is exp
        assert cp.match(txt) is exp
        assert cp.search(txt) is exp
    dt_large = time.perf_counter() - t1
    assert dt_large < 2.0, f"NFA linear-time gate exceeded 2.0s: {dt_large:.3f}s"
