#!/usr/bin/env bash
# Oracle: replace ONLY the body of parse_duration (below its docstring).
set -euo pipefail
PY="$(command -v python3.12 || command -v python3)"
"$PY" - <<'PYEOF'
import ast
from pathlib import Path

p = Path("textkit/durations.py")
src = p.read_text()
lines = src.splitlines(keepends=True)
fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "parse_duration")
doc_end = fn.body[0].end_lineno          # last line of the docstring
body_end = fn.end_lineno                 # last line of the function

new_body = '''    s = text.strip()
    sign = 1
    if s.startswith("-"):
        sign = -1
        s = s[1:]
    if not s:
        raise ValueError("empty duration: %r" % text)
    if re.fullmatch(r"[0-9]+(?:\\.[0-9]+)?", s):
        return timedelta(seconds=sign * float(s))
    component = re.compile(r"([0-9]+(?:\\.[0-9]+)?)(ms|d|h|m|s)", re.IGNORECASE)
    ranks = list(UNIT_SECONDS)
    total = 0.0
    pos = 0
    last_rank = -1
    while True:
        m = component.match(s, pos)
        if not m:
            raise ValueError("invalid duration: %r" % text)
        unit = m.group(2).lower()
        rank = ranks.index(unit)
        if rank <= last_rank:
            raise ValueError("repeated or out-of-order unit %r in %r" % (unit, text))
        last_rank = rank
        total += float(m.group(1)) * UNIT_SECONDS[unit]
        pos = m.end()
        if pos == len(s):
            break
        if s[pos] == " ":
            pos += 1
    return timedelta(seconds=sign * total)
'''
lines[doc_end:body_end] = [new_body]
p.write_text("".join(lines))
PYEOF
"$PY" -m unittest discover -s tests -t . -q
