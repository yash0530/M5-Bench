"""Verifier for terminal_ops/01_broken_build_matrix."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import sys
import tempfile
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

import m5verify as mv  # noqa: E402

PROTECTED = ["docs/", "include/", "c_tests/", "checks/", "fixtures/", "README.md"]
ALLOWED = ["Makefile", "src/", "py/", "ci/", "build/", "dist/"]

HIDDEN_C_TEST = r"""
#include "metrics.h"
#include <limits.h>
#include <stdio.h>

#define CHECK(cond)                                                          \
    do {                                                                     \
        if (!(cond)) {                                                       \
            fprintf(stderr, "CHECK failed (%s:%d): %s\n", __FILE__, __LINE__, #cond); \
            return 1;                                                        \
        }                                                                    \
    } while (0)

int main(void) {
    /* Extreme 64-bit spread that breaks subtraction-based qsort comparators */
    const int64_t orig[5] = {
        3000000000LL,
        -3000000000LL,
        0LL,
        5000000000LL,
        -5000000000LL
    };
    const int64_t expected_orig[5] = {
        3000000000LL, -3000000000LL, 0LL, 5000000000LL, -5000000000LL
    };
    int64_t out = 0;
    CHECK(fm_percentile(orig, 5, 0, &out) == 0 && out == -5000000000LL);
    CHECK(fm_percentile(orig, 5, 25, &out) == 0 && out == -3000000000LL);
    CHECK(fm_percentile(orig, 5, 50, &out) == 0 && out == 0LL);
    CHECK(fm_percentile(orig, 5, 75, &out) == 0 && out == 3000000000LL);
    CHECK(fm_percentile(orig, 5, 100, &out) == 0 && out == 5000000000LL);
    /* Verify input array was not mutated */
    for (int i = 0; i < 5; i++) {
        CHECK(orig[i] == expected_orig[i]);
    }
    CHECK(fm_sum(orig, 5) == 0LL);

    /* Single element */
    const int64_t one[1] = {4200000000LL};
    fm_stats_t st;
    CHECK(fm_compute_stats(one, 1, &st) == 0);
    CHECK(st.count == 1 && st.sum == 4200000000LL && st.min == 4200000000LL);
    CHECK(st.max == 4200000000LL && st.p50 == 4200000000LL && st.p95 == 4200000000LL);

    /* Ringbuf edge cases: cap=1 and partial snapshot */
    fm_ringbuf_t rb;
    CHECK(fm_ringbuf_init(&rb, 1) == 0);
    CHECK(fm_ringbuf_push(&rb, 11) == 0);
    CHECK(fm_ringbuf_push(&rb, 22) == 0);
    int64_t s1[2] = {0};
    CHECK(fm_ringbuf_snapshot(&rb, s1, 2) == 1 && s1[0] == 22);
    fm_ringbuf_free(&rb);

    CHECK(fm_ringbuf_init(&rb, 4) == 0);
    for (int64_t v = 1; v <= 6; v++) {
        CHECK(fm_ringbuf_push(&rb, v) == 0);
    }
    int64_t s2[2] = {0};
    CHECK(fm_ringbuf_snapshot(&rb, s2, 2) == 2 && s2[0] == 3 && s2[1] == 4);
    fm_ringbuf_free(&rb);

    printf("hidden c_tests passed\n");
    return 0;
}
"""

HIDDEN_PY_TEST = r"""
import os
import sys
from pathlib import Path

sys.path.insert(0, os.getcwd())
import py.fastmetrics as fm

vals = [5_000_000_000, -1_000_000_000, 2_000_000_000, 4_000_000_000]
assert fm.sum_i64(vals) == 10_000_000_000
assert abs(fm.mean_i64(vals) - 2_500_000_000.0) < 1e-6
assert fm.percentile_i64(vals, 0) == -1_000_000_000
assert fm.percentile_i64(vals, 50) == 2_000_000_000
assert fm.percentile_i64(vals, 100) == 5_000_000_000
st = fm.compute_stats(vals)
assert st["count"] == 4 and st["sum"] == 10_000_000_000
print("hidden py_tests passed")
"""


def verify_report_file(root: Path, shlib_ext: str) -> list[str]:
    errs: list[str] = []
    rpt_path = root / "dist" / "matrix_report.json"
    if not rpt_path.is_file():
        return ["missing dist/matrix_report.json"]
    try:
        rpt = json.loads(rpt_path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        return [f"invalid dist/matrix_report.json: {exc}"]

    expected_platform = platform.system().lower()
    if rpt.get("platform") != expected_platform:
        errs.append(f"platform={rpt.get('platform')!r}, expected {expected_platform!r}")
    if rpt.get("all_passed") is not True:
        errs.append(f"all_passed={rpt.get('all_passed')!r}, expected True")

    profiles = rpt.get("profiles")
    if not isinstance(profiles, dict):
        return errs + ["profiles is not an object"]
    for prof in ("debug", "release"):
        cell = profiles.get(prof)
        if not isinstance(cell, dict):
            errs.append(f"missing profile {prof}")
            continue
        for flag in ("c_test_pass", "py_test_pass", "cli_pass"):
            if cell.get(flag) is not True:
                errs.append(f"{prof}.{flag}={cell.get(flag)!r}")
        arts = cell.get("artifacts")
        if not isinstance(arts, dict):
            errs.append(f"{prof}.artifacts missing")
            continue
        expected_paths = {
            "static_lib": f"build/{prof}/libfastmetrics.a",
            "shared_lib": f"build/{prof}/libfastmetrics.{shlib_ext}",
            "cli": f"build/{prof}/fastmetrics",
        }
        for k, exp_rel in expected_paths.items():
            entry = arts.get(k)
            if not isinstance(entry, dict) or entry.get("path") != exp_rel:
                errs.append(f"{prof}.artifacts.{k}.path mismatch: {entry!r}")
                continue
            p = root / exp_rel
            if not p.is_file():
                errs.append(f"missing artifact on disk: {exp_rel}")
                continue
            data = p.read_bytes()
            if entry.get("size") != len(data):
                errs.append(f"{exp_rel} size mismatch: {entry.get('size')} vs {len(data)}")
            digest = hashlib.sha256(data).hexdigest()
            if entry.get("sha256") != digest:
                errs.append(f"{exp_rel} sha256 mismatch")
    return errs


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

    shlib_ext = "dylib" if platform.system() == "Darwin" else "so"
    post_agent_report_errs = verify_report_file(base, shlib_ext)
    details["post_agent_report_errors"] = post_agent_report_errs

    ws = mv.sandbox_copy(base)
    ext_tmp = Path(tempfile.mkdtemp(prefix="m5v_ext_"))
    try:
        mv.restore_from_pristine(ws, pristine, ["docs", "include", "c_tests", "checks", "fixtures", "README.md"])
        # Clean build & dist and verify ci/build_matrix.sh builds everything cleanly from scratch
        shutil.rmtree(ws / "build", ignore_errors=True)
        shutil.rmtree(ws / "dist", ignore_errors=True)

        matrix_res = mv.run(
            ["bash", "ci/build_matrix.sh"],
            cwd=ws,
            timeout=60,
            env={"M5BENCH_PYTHON": sys.executable},
        )
        details["matrix_rebuild"] = matrix_res
        rebuild_errs = verify_report_file(ws, shlib_ext) if matrix_res["rc"] == 0 else ["ci/build_matrix.sh failed"]
        details["rebuild_report_errors"] = rebuild_errs

        # Reject invalid PROFILE
        bad_prof = mv.run(["make", "PROFILE=bogus", "all"], cwd=ws, timeout=15)
        details["invalid_profile_rc"] = bad_prof["rc"]

        # Verify rpath: execute CLI from an external directory with no DYLD_LIBRARY_PATH/LD_LIBRARY_PATH
        rpath_ok = True
        rpath_results = {}
        clean_env = {k: v for k, v in os.environ.items() if k not in ("DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH")}
        expected_cli = json.loads((ws / "fixtures" / "expected_sample.json").read_text(encoding="utf-8"))
        for prof in ("debug", "release"):
            cli_abs = str((ws / "build" / prof / "fastmetrics").resolve())
            sample_abs = str((ws / "fixtures" / "sample.dat").resolve())
            r = mv.run([cli_abs, sample_abs], cwd=ext_tmp, timeout=15, env=clean_env)
            ok = False
            if r["rc"] == 0:
                try:
                    got = json.loads(r["stdout"])
                    ok = (
                        got.get("count") == expected_cli["count"]
                        and got.get("sum") == expected_cli["sum"]
                        and got.get("p50") == expected_cli["p50"]
                        and got.get("p95") == expected_cli["p95"]
                    )
                except ValueError:
                    ok = False
            rpath_results[prof] = {"rc": r["rc"], "ok": ok, "stderr": r["stderr"]}
            if not ok:
                rpath_ok = False
        details["rpath_cli_checks"] = rpath_results

        # Hidden C test compiled against build/release/libfastmetrics.a
        hid_c = ext_tmp / "hidden_c_test.c"
        hid_bin = ext_tmp / "hidden_c_test"
        hid_c.write_text(HIDDEN_C_TEST, encoding="utf-8")
        cc = os.environ.get("CC", "cc")
        c_compile = mv.run(
            [cc, "-std=c11", "-Wall", "-Wextra", "-Werror", f"-I{ws / 'include'}",
             str(hid_c), str(ws / "build" / "release" / "libfastmetrics.a"), "-o", str(hid_bin)],
            cwd=ws,
            timeout=20,
        )
        c_run = mv.run([str(hid_bin)], cwd=ext_tmp, timeout=15) if c_compile["rc"] == 0 else {"rc": -1}
        details["hidden_c_compile"] = c_compile
        details["hidden_c_run"] = c_run

        # Hidden Python ctypes test against BOTH debug and release shared libs
        hid_py = ext_tmp / "hidden_py_test.py"
        hid_py.write_text(HIDDEN_PY_TEST, encoding="utf-8")
        py_results = {}
        py_ok = True
        for prof in ("debug", "release"):
            shlib_abs = str((ws / "build" / prof / f"libfastmetrics.{shlib_ext}").resolve())
            pr = mv.run(
                [sys.executable, str(hid_py)],
                cwd=ws,
                timeout=20,
                env={"FASTMETRICS_LIB": shlib_abs},
            )
            py_results[prof] = pr
            if pr["rc"] != 0:
                py_ok = False
        details["hidden_py_tests"] = py_results

        # Regression: make PROFILE=debug test & make PROFILE=release test
        reg_debug = mv.run(["make", "PROFILE=debug", f"PYTHON={sys.executable}", "test"], cwd=ws, timeout=30)
        reg_release = mv.run(["make", "PROFILE=release", f"PYTHON={sys.executable}", "test"], cwd=ws, timeout=30)
        details["regression_debug"] = reg_debug
        details["regression_release"] = reg_release
    finally:
        shutil.rmtree(ws.parent, ignore_errors=True)
        shutil.rmtree(ext_tmp, ignore_errors=True)

    functional = (
        not post_agent_report_errs
        and matrix_res["rc"] == 0
        and not rebuild_errs
        and bad_prof["rc"] != 0
        and rpath_ok
        and c_compile["rc"] == 0
        and c_run["rc"] == 0
        and py_ok
    )
    regression = reg_debug["rc"] == 0 and reg_release["rc"] == 0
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
