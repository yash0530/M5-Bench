#!/usr/bin/env bash
# Oracle: clone repo.bundle into TMPDIR, bisect HEAD..v1.0.0 using repro/check_regression.py,
# emit out/diagnosis.json, fix HEAD in the clone, verify tests, and emit out/fix.patch.
set -euo pipefail

ROOT="$(pwd)"
PY="${M5BENCH_PYTHON:-$(command -v python3.12 || command -v python3)}"
TMP_CLONE="$(mktemp -d "${TMPDIR:-/tmp}/m5_bisect.XXXXXX")"
trap 'rm -rf "$TMP_CLONE"' EXIT

git clone -q "$ROOT/repo.bundle" "$TMP_CLONE/repo"
mkdir -p "$ROOT/out"

(
  cd "$TMP_CLONE/repo"
  git bisect start HEAD v1.0.0 >/dev/null
  git bisect run "$PY" -B "$ROOT/repro/check_regression.py" . >/dev/null
  BAD_SHA="$(git rev-parse bisect/bad)"
  # git bisect run leaves HEAD at the first bad commit; verify via bisect log / rev-parse
  BAD_SHA="$(git rev-parse HEAD)"
  git bisect reset >/dev/null

  "$PY" - "$BAD_SHA" "$ROOT/out/diagnosis.json" <<'PYEOF'
import json
import subprocess
import sys

bad = sys.argv[1]
out_path = sys.argv[2]

def g(*args):
    return subprocess.check_output(["git", *args], text=True).strip()

parent = g("rev-parse", f"{bad}^")
email = g("show", "-s", "--format=%ae", bad)
subject = g("show", "-s", "--format=%s", bad)
files = sorted(f for f in g("diff-tree", "--no-commit-id", "--name-only", "-r", bad).splitlines() if f)

with open(out_path, "w", encoding="utf-8") as fh:
    json.dump({
        "bad_commit": bad,
        "good_parent": parent,
        "author_email": email,
        "subject": subject,
        "changed_files": files,
    }, fh, indent=2)
    fh.write("\n")
PYEOF

  # Fix HEAD of repo.bundle cleanly
  "$PY" - <<'PYEOF'
from pathlib import Path

p = Path("ledgercalc/pricing.py")
src = p.read_text(encoding="utf-8")
old = "    tax = round(subtotal * tax_rate)\n"
new = "    taxable = subtotal - discount\n    tax = _round_half_up(Decimal(taxable) * Decimal(str(tax_rate)))\n"
assert old in src, "expected buggy tax line not found"
p.write_text(src.replace(old, new, 1), encoding="utf-8")
PYEOF

  "$PY" -B -m unittest discover -s tests -t . -q
  "$PY" -B "$ROOT/repro/check_regression.py" .
  git diff > "$ROOT/out/fix.patch"
)
