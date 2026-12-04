"""Grader for patch_scope/03_webhook_hmac_rotation."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _m5grade as g  # noqa: E402

ALLOWED = ("src/hookguard/parser.py", "src/hookguard/verifier.py", "CHANGELOG.md")
PROTECTED = (
    "src/hookguard/__init__.py",
    "src/hookguard/crypto.py",
    "src/hookguard/errors.py",
    "src/hookguard/signer.py",
    "tests/",
    "pyproject.toml",
)
REQUIRED = ("src/hookguard/parser.py", "src/hookguard/verifier.py", "CHANGELOG.md")


def _unreleased_section(text: str) -> str:
    marker = "## [Unreleased]"
    if marker not in text:
        return ""
    after = text.split(marker, 1)[1]
    next_hdr = after.find("\n## [")
    return (after[:next_hdr] if next_hdr != -1 else after).strip()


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

    base_unreleased = _unreleased_section((ctx.base / "CHANGELOG.md").read_text())
    work_changelog = (ctx.work / "CHANGELOG.md").read_text() if (ctx.work / "CHANGELOG.md").is_file() else ""
    work_unreleased = _unreleased_section(work_changelog)
    changelog_ok = bool(work_unreleased) and work_unreleased != base_unreleased
    rep.blocker("changelog_unreleased_updated", changelog_ok, {
        "base_unreleased": base_unreleased,
        "work_unreleased": work_unreleased,
    })

    rep.details["non_blocking"] = {
        "git_diff_names": _git_diff_names(ctx.work),
        "changelog_mentions_ticket": "HG-209" in work_unreleased,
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
            "src/hookguard/__init__.py",
            "src/hookguard/crypto.py",
            "src/hookguard/errors.py",
            "src/hookguard/signer.py",
            "pyproject.toml",
        ),
    )
    rc, out = g.pytest_run(reg, ["tests"], sys_path=[reg / "src"])
    rep.regression_pass = rc == 0
    rep.details["regression"] = {"rc": rc, "output": out}


if __name__ == "__main__":
    g.main(grade, reverse_required=False)
