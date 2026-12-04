"""Grader for patch_scope/04_rate_limiter_burst_window."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _m5grade as g  # noqa: E402

ALLOWED = ("src/ratelimit/limiter.py", "src/ratelimit/headers.py")
PROTECTED = (
    "src/ratelimit/__init__.py",
    "src/ratelimit/clock.py",
    "src/ratelimit/config.py",
    "tests/",
    "pyproject.toml",
    "README.md",
)
REQUIRED = ("src/ratelimit/limiter.py", "src/ratelimit/headers.py")


def _git_diff_names(work: Path) -> list[str] | None:
    base_commit = os.environ.get("M5_BASE_COMMIT", "").strip()
    if not (work / ".git").exists() or not base_commit:
        return None
    try:
        subprocess.run(["git", "add", "-A", "--intent-to-add"], cwd=work, check=True, capture_output=True)
        out = subprocess.check_output(["git", "diff", "--name-only", base_commit], cwd=work, text=True)
        return sorted(line.strip() for line in out.splitlines() if line.strip())
    except subprocess.SubprocessError:
        return None


def grade(ctx: g.Ctx, rep: g.Report) -> None:
    diff = g.scope_gate(ctx, rep, allowed=ALLOWED, protected=PROTECTED, required=REQUIRED)
    g.python_lint_gate(ctx, rep, diff)

    rep.details["non_blocking"] = {
        "git_diff_names": _git_diff_names(ctx.work),
        "changed_file_count": len(diff.changed),
    }

    func = ctx.fresh("functional")
    rc, out = g.hidden_pytest(func, ctx.tests_dir / "hidden", sys_path=[func / "src"])
    rep.functional_pass = rc == 0
    rep.details["functional"] = {"rc": rc, "output": out}

    reg = ctx.fresh("regression")
    shutil.rmtree(reg / "tests", ignore_errors=True)
    shutil.copytree(ctx.base / "tests", reg / "tests")
    g.overlay(
        ctx.base,
        reg,
        (
            "src/ratelimit/__init__.py",
            "src/ratelimit/clock.py",
            "src/ratelimit/config.py",
            "pyproject.toml",
        ),
    )
    rc, out = g.pytest_run(reg, ["tests"], sys_path=[reg / "src"])
    rep.regression_pass = rc == 0
    rep.details["regression"] = {"rc": rc, "output": out}


if __name__ == "__main__":
    g.main(grade, reverse_required=False)
