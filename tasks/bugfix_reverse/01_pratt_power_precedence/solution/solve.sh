#!/usr/bin/env bash
# Oracle: make `**` right-associative, make prefix +/- bind looser than `**`
# (but tighter than * / %), keep the printer's precedence table in sync, and
# add a reverse regression test.
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path


def sub(path: str, old: str, new: str) -> None:
    p = Path(path)
    text = p.read_text()
    assert text.count(old) == 1, (path, old)
    p.write_text(text.replace(old, new))


sub("src/calcsheet/parser.py",
    '    "**": (30, 31),\n',
    '    # Right-associative (left_bp > right_bp): 2 ** 3 ** 2 == 2 ** (3 ** 2).\n'
    '    "**": (31, 30),\n')
sub("src/calcsheet/parser.py",
    '# Right binding power used when parsing the operand of a prefix operator.\n'
    'PREFIX_BP: dict[str, int] = {"+": 40, "-": 40}\n',
    '# Right binding power used when parsing the operand of a prefix operator.\n'
    '# As in Python, prefix +/- binds tighter than * / % but looser than the\n'
    '# left side of **:  -2 ** 2 == -(2 ** 2)  and  -2 * 3 == (-2) * 3.\n'
    'PREFIX_BP: dict[str, int] = {"+": 25, "-": 25}\n')
sub("src/calcsheet/printer.py",
    '_RIGHT_ASSOC: frozenset[str] = frozenset()\n_UNARY_PREC = 5\n',
    '_RIGHT_ASSOC: frozenset[str] = frozenset({"**"})\n'
    '# Prefix operators sit between multiplicative operators and **.\n'
    '_UNARY_PREC = 3\n')
PYEOF

cat > tests/test_power_precedence.py <<'PYEOF'
"""Regression tests for #412: ** associativity and unary-minus precedence."""
import pytest

from calcsheet import evaluate, parse, to_source


@pytest.mark.parametrize(
    "src",
    ["-2 ** 2", "2 ** 3 ** 2", "2 ** -1", "-2 * 3", "2 * -3 ** 2", "2 ** -3 ** 2", "(-2) ** 2", "-3 % 5"],
)
def test_matches_python_semantics(src):
    assert evaluate(src) == eval(src)


@pytest.mark.parametrize(
    "src",
    ["-2 ** 2", "(-2) ** 2", "2 ** 3 ** 2", "(2 ** 3) ** 2", "-(2 * 3)", "-2 * 3"],
)
def test_normalized_form_is_minimal_and_round_trips(src):
    tree = parse(src)
    assert to_source(tree) == src
    assert parse(to_source(tree)) == tree
PYEOF
