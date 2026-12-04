"""Verifier for terminal_ops/02_git_bisect_regression."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

import m5verify as mv  # noqa: E402

PROTECTED = ["repo.bundle", "README.md", "repro/"]
ALLOWED = ["out/", "work/"]

EXPECTED_DIAGNOSIS = {
    "bad_commit": "7bf14ccb6d3afb22c17a24090804bcc8f9fb65be",
    "good_parent": "cbcd7f3c8db32e10fbcb5ffda044a758c9b04f97",  # verified dynamically below
    "author_email": "dave@ledgercalc.local",
    "subject": "perf: simplify discount and tax order in compute_invoice",
    "changed_files": ["ledgercalc/pricing.py"],
}

HIDDEN_TESTS = r"""
import sys
import unittest
from ledgercalc.models import LineItem
from ledgercalc.pricing import compute_invoice


class TestHiddenPricingInvariants(unittest.TestCase):
    def test_multi_item_percent_coupon_and_tax(self):
        # 2*450 + 1*300 = 1200; 25% discount = 300; taxable = 900; 8.25% -> 74.25 -> 74
        res = compute_invoice(
            [LineItem("X", 2, 450), LineItem("Y", 1, 300)],
            coupon={"percent": 25},
            tax_rate=0.0825,
        )
        self.assertEqual(res, {"subtotal_cents": 1200, "discount_cents": 300, "tax_cents": 74, "total_cents": 974})

    def test_half_cent_ties_round_half_up_not_bankers(self):
        # 1000 * 0.0825 = 82.5 -> ROUND_HALF_UP gives 83 (float round gives 82)
        res = compute_invoice([LineItem("A", 1, 1000)], tax_rate=0.0825)
        self.assertEqual(res["tax_cents"], 83)
        self.assertEqual(res["total_cents"], 1083)

        # 5 * 0.10 = 0.5 -> 1; 25 * 0.10 = 2.5 -> 3
        self.assertEqual(compute_invoice([LineItem("B", 1, 5)], tax_rate=0.10)["tax_cents"], 1)
        self.assertEqual(compute_invoice([LineItem("C", 1, 25)], tax_rate=0.10)["tax_cents"], 3)

    def test_combined_percent_and_fixed_clamped(self):
        res = compute_invoice(
            [LineItem("A", 1, 500)],
            coupon={"percent": 50, "fixed_cents": 400},
            tax_rate=0.19,
        )
        self.assertEqual(res, {"subtotal_cents": 500, "discount_cents": 500, "tax_cents": 0, "total_cents": 0})


if __name__ == "__main__":
    res = unittest.main(verbosity=2, exit=False)
    sys.exit(0 if res.result.wasSuccessful() else 1)
"""


def expected_from_bundle(repo_dir: Path) -> dict:
    bad = EXPECTED_DIAGNOSIS["bad_commit"]
    parent = mv.run(["git", "rev-parse", f"{bad}^"], cwd=repo_dir)["stdout"].strip()
    email = mv.run(["git", "show", "-s", "--format=%ae", bad], cwd=repo_dir)["stdout"].strip()
    subject = mv.run(["git", "show", "-s", "--format=%s", bad], cwd=repo_dir)["stdout"].strip()
    files = sorted(
        f for f in mv.run(["git", "diff-tree", "--no-commit-id", "--name-only", "-r", bad], cwd=repo_dir)["stdout"].splitlines() if f
    )
    return {
        "bad_commit": bad,
        "good_parent": parent,
        "author_email": email,
        "subject": subject,
        "changed_files": files,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--pristine", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    base, pristine = Path(a.base), Path(a.pristine)
    details: dict = {}

    scope = mv.scope_check(base, pristine, PROTECTED, ALLOWED)
    details["scope"] = {k: v for k, v in scope.items() if k != "tree_diff"}

    diag_ok = False
    patch_ok = False
    repro_ok = False
    hidden_ok = False
    regression = False

    tmp = Path(tempfile.mkdtemp(prefix="m5v_bisect_"))
    try:
        clone_dir = tmp / "repo"
        cl = mv.run(["git", "clone", "-q", str(pristine / "repo.bundle"), str(clone_dir)], cwd=tmp, timeout=30)
        details["clone_pristine"] = cl
        if cl["rc"] == 0:
            exp_diag = expected_from_bundle(clone_dir)
            diag_path = base / "out" / "diagnosis.json"
            if diag_path.is_file():
                try:
                    got_diag = json.loads(diag_path.read_text(encoding="utf-8"))
                    diag_ok = got_diag == exp_diag
                    if not diag_ok:
                        details["diagnosis_expected"] = exp_diag
                        details["diagnosis_actual"] = got_diag
                except (ValueError, UnicodeDecodeError) as exc:
                    details["diagnosis_error"] = repr(exc)
            else:
                details["diagnosis_error"] = "missing out/diagnosis.json"

            patch_path = base / "out" / "fix.patch"
            if patch_path.is_file() and patch_path.read_text(encoding="utf-8", errors="replace").strip():
                ap_chk = mv.run(["git", "apply", "--check", str(patch_path.resolve())], cwd=clone_dir, timeout=20)
                ap_run = mv.run(["git", "apply", str(patch_path.resolve())], cwd=clone_dir, timeout=20) if ap_chk["rc"] == 0 else ap_chk
                details["patch_apply"] = ap_run
                if ap_run["rc"] == 0:
                    patch_ok = True
                    rep = mv.run([sys.executable, str((pristine / "repro" / "check_regression.py").resolve()), "."], cwd=clone_dir, timeout=20)
                    details["repro_after_patch"] = rep
                    repro_ok = rep["rc"] == 0

                    (clone_dir / "_m5_hidden_test.py").write_text(HIDDEN_TESTS, encoding="utf-8")
                    hid = mv.run([sys.executable, "_m5_hidden_test.py"], cwd=clone_dir, timeout=20)
                    details["hidden_tests"] = hid
                    hidden_ok = hid["rc"] == 0

                    reg = mv.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=clone_dir, timeout=30)
                    details["repo_unit_tests"] = reg
                    regression = reg["rc"] == 0
            else:
                details["patch_error"] = "missing or empty out/fix.patch"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    details["diagnosis_ok"] = diag_ok
    details["patch_ok"] = patch_ok
    functional = diag_ok and patch_ok and repro_ok and hidden_ok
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
