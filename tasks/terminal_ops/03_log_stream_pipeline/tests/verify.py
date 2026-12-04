"""Verifier for terminal_ops/03_log_stream_pipeline."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

import gen_logs  # noqa: E402
import m5verify as mv  # noqa: E402
import reference  # noqa: E402

PROTECTED = ["logs/", "docs/", "checks/"]
ALLOWED = ["pipeline/", "out/", "README.md"]
IGNORE = ["out/*"]


def compare(expected, actual, path="$", diffs=None):
    if diffs is None:
        diffs = []
    if len(diffs) >= 12:
        return diffs
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            diffs.append("%s: expected object, got %r" % (path, type(actual).__name__))
            return diffs
        keys = set(expected) | set(actual)
        for k in sorted(keys, key=lambda k: (isinstance(expected.get(k), (dict, list)), str(k))):
            if k not in actual:
                diffs.append("%s.%s: missing" % (path, k))
            elif k not in expected:
                diffs.append("%s.%s: unexpected key" % (path, k))
            else:
                compare(expected[k], actual[k], "%s.%s" % (path, k), diffs)
    elif isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            diffs.append("%s: expected %r, got %r" % (path, expected, actual))
        else:
            for i, (e, a) in enumerate(zip(expected, actual)):
                compare(e, a, "%s[%d]" % (path, i), diffs)
    elif path.endswith(".error_rate"):
        if not isinstance(actual, (int, float)) or isinstance(actual, bool) or abs(float(actual) - expected) > 0.00005 + 1e-12:
            diffs.append("%s: expected %r, got %r" % (path, expected, actual))
    else:
        if type(expected) is int and (type(actual) is not int or actual != expected):
            diffs.append("%s: expected %r, got %r" % (path, expected, actual))
        elif type(expected) is not int and expected != actual:
            diffs.append("%s: expected %r, got %r" % (path, expected, actual))
    return diffs


def run_case(ws: Path, log_dir: Path, label: str) -> dict:
    out_dir = Path(tempfile.mkdtemp(prefix="m5v_out_"))
    try:
        res = mv.run(["bash", "pipeline/run.sh", str(log_dir), str(out_dir)], cwd=ws, timeout=40)
        expected = reference.summarize(str(log_dir))
        summary = out_dir / "summary.json"
        if res["rc"] != 0 or not summary.exists():
            return {"case": label, "pass": False, "rc": res["rc"], "stderr": res["stderr"][-1500:]}
        try:
            actual = json.loads(summary.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            return {"case": label, "pass": False, "error": "summary.json not valid JSON: %s" % exc}
        diffs = compare(expected, actual)
        return {"case": label, "pass": not diffs, "diffs": diffs}
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--pristine", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    details = {}
    scope = mv.scope_check(a.base, a.pristine, PROTECTED, ALLOWED, IGNORE)
    details["scope"] = scope

    ws = mv.sandbox_copy(a.base)
    hidden = Path(tempfile.mkdtemp(prefix="m5v_hidden_"))
    try:
        mv.restore_from_pristine(ws, a.pristine, ["logs", "checks", "docs"])
        cases = [run_case(ws, ws / "logs", "workspace_logs")]
        gen_logs.build(str(hidden / "h1"), 4242, 1.3)
        cases.append(run_case(ws, hidden / "h1", "hidden_seed_4242"))
        gen_logs.build(str(hidden / "h2"), 99, 0.4)
        os.remove(str(hidden / "h2" / "access.log.3.gz"))
        cases.append(run_case(ws, hidden / "h2", "hidden_seed_99_missing_rotation"))
        details["functional_cases"] = cases
        functional = all(c["pass"] for c in cases)

        reg = mv.run(["bash", "checks/check_sample.sh"], cwd=ws, timeout=40)
        details["regression_check_sample"] = {k: reg[k] for k in ("rc", "stdout", "stderr")}
        regression = reg["rc"] == 0
    finally:
        shutil.rmtree(ws.parent, ignore_errors=True)
        shutil.rmtree(hidden, ignore_errors=True)

    blockers = scope["scope_pass"]
    mv.write_outputs(
        a.out,
        functional_pass=functional,
        regression_pass=regression,
        scope_pass=scope["scope_pass"],
        blockers_passed=blockers,
        details=details,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
