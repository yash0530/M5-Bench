"""Shared, stdlib-only helpers for M5-Bench task verifiers (TL-3 task family).

Every task's ``tests/verify.py`` imports this module. It provides:

* tree snapshots + diffing against the pristine ``<task>/workspace`` copy
  (authoritative scope signal — survives an agent that ``git commit``s its edits),
* a ``git diff`` cross-check against the harness' root commit when available,
* glob-based protected/allowed path enforcement,
* sandboxed copies of the post-agent workspace for functional checks,
* the canonical ``reward.txt`` + ``verifier_report.json`` writer.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

IGNORE_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".m5bench_verifier",
}
IGNORE_FILE_GLOBS = ("*.pyc", "*.pyo", ".DS_Store")


def _ignored(rel: str, extra_ignore: Sequence[str]) -> bool:
    parts = rel.split("/")
    if any(p in IGNORE_DIRS for p in parts[:-1]):
        return True
    name = parts[-1]
    if any(fnmatch.fnmatch(name, g) for g in IGNORE_FILE_GLOBS):
        return True
    return match_any(rel, extra_ignore)


def match_any(path: str, globs: Iterable[str]) -> bool:
    """Glob match where ``dir/`` means "anything below dir" and ``*`` spans ``/``."""
    for g in globs:
        if g.endswith("/"):
            if path == g[:-1] or path.startswith(g):
                return True
        elif fnmatch.fnmatchcase(path, g):
            return True
    return False


def _hash_file(p: str) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot(root: str | Path, extra_ignore: Sequence[str] = ()) -> Dict[str, str]:
    root = str(root)
    out: Dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS]
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if _ignored(rel, extra_ignore):
                continue
            if os.path.islink(full):
                out[rel] = "symlink:" + os.readlink(full)
            elif os.path.isfile(full):
                out[rel] = _hash_file(full)
    return out


def diff_trees(base: str | Path, pristine: str | Path, extra_ignore: Sequence[str] = ()) -> Dict[str, List[str]]:
    a = snapshot(pristine, extra_ignore)
    b = snapshot(base, extra_ignore)
    return {
        "added": sorted(set(b) - set(a)),
        "deleted": sorted(set(a) - set(b)),
        "modified": sorted(k for k in set(a) & set(b) if a[k] != b[k]),
    }


def _git(base: str | Path, *args: str) -> Optional[str]:
    try:
        r = subprocess.run(
            ["git", "-C", str(base), *args],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return r.stdout


def git_changed(base: str | Path, extra_ignore: Sequence[str] = ()) -> Optional[List[str]]:
    """Paths changed vs. the repo's root commit (committed, staged, unstaged, untracked)."""
    if not (Path(base) / ".git").exists():
        return None
    roots = _git(base, "rev-list", "--max-parents=0", "HEAD")
    if not roots or not roots.strip():
        return None
    root = roots.split()[-1]
    names = set()
    diff = _git(base, "-c", "core.quotepath=off", "diff", "--name-only", root)
    if diff is not None:
        names.update(x for x in diff.splitlines() if x)
    untracked = _git(base, "-c", "core.quotepath=off", "ls-files", "--others", "--exclude-standard")
    if untracked is not None:
        names.update(x for x in untracked.splitlines() if x)
    return sorted(n for n in names if not _ignored(n, extra_ignore))


def scope_check(
    base: str | Path,
    pristine: str | Path,
    protected: Sequence[str],
    allowed: Optional[Sequence[str]] = None,
    extra_ignore: Sequence[str] = (),
) -> Dict[str, Any]:
    d = diff_trees(base, pristine, extra_ignore)
    changed = set(d["added"]) | set(d["deleted"]) | set(d["modified"])
    g = git_changed(base, extra_ignore)
    if g is not None:
        changed |= set(g)
    protected_violations = sorted(p for p in changed if match_any(p, protected))
    out_of_scope = sorted(p for p in changed if allowed is not None and not match_any(p, allowed))
    return {
        "scope_pass": not protected_violations and not out_of_scope,
        "changed": sorted(changed),
        "tree_diff": d,
        "git_changed": g,
        "protected_violations": protected_violations,
        "out_of_scope": out_of_scope,
    }


def sandbox_copy(base: str | Path, prefix: str = "m5v_") -> Path:
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    dst = tmp / "ws"
    shutil.copytree(
        str(base),
        str(dst),
        symlinks=True,
        ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", "*.pyc"),
    )
    return dst


def restore_from_pristine(sandbox: Path, pristine: str | Path, rel_paths: Sequence[str]) -> None:
    """Overwrite sandbox paths (files or dirs) with pristine copies."""
    for rel in rel_paths:
        src = Path(pristine) / rel
        dst = sandbox / rel
        if dst.is_dir() and not dst.is_symlink():
            shutil.rmtree(dst)
        elif dst.exists() or dst.is_symlink():
            dst.unlink()
        if src.is_dir():
            shutil.copytree(str(src), str(dst))
        elif src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(src), str(dst))


def run(cmd: Sequence[str], cwd: str | Path, timeout: int = 60, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    e = dict(os.environ)
    e.pop("PYTHONPATH", None)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    e["LC_ALL"] = e.get("LC_ALL") or "C.UTF-8"
    if env:
        e.update(env)
    try:
        r = subprocess.run(list(cmd), cwd=str(cwd), capture_output=True, timeout=timeout, env=e)
        return {
            "rc": r.returncode,
            "stdout": r.stdout.decode("utf-8", "replace")[-4000:],
            "stderr": r.stderr.decode("utf-8", "replace")[-4000:],
            "timeout": False,
        }
    except subprocess.TimeoutExpired as exc:
        return {"rc": -9, "stdout": "", "stderr": "timeout after %ss" % exc.timeout, "timeout": True}
    except OSError as exc:
        return {"rc": -1, "stdout": "", "stderr": repr(exc), "timeout": False}


def python_exe() -> str:
    return sys.executable


def write_outputs(
    out_dir: str | Path,
    *,
    functional_pass: bool,
    regression_pass: bool,
    scope_pass: bool,
    blockers_passed: bool,
    details: Dict[str, Any],
    reverse_test_pass: Optional[bool] = None,
) -> int:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ok = bool(functional_pass and regression_pass and scope_pass and blockers_passed)
    if reverse_test_pass is False:
        ok = False
    reward = 1 if ok else 0
    report = {
        "functional_pass": bool(functional_pass),
        "reverse_test_pass": reverse_test_pass,
        "regression_pass": bool(regression_pass),
        "scope_pass": bool(scope_pass),
        "blockers_passed": bool(blockers_passed),
        "reward": reward,
        "details": details,
    }
    (out / "verifier_report.json").write_text(json.dumps(report, indent=2, sort_keys=True, default=str) + "\n")
    (out / "reward.txt").write_text("%d" % reward)
    return reward
