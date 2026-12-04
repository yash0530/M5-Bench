"""M5-Bench verifier helpers.

This module is vendored verbatim into every task's ``tests/`` directory so each
task stays self-contained. Keep all copies byte-identical.

The grader never mutates the agent workspace: every check runs inside a fresh
temporary copy. All results are fail-closed (``reward.txt`` is ``0`` unless every
gate explicitly passes).
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

IGNORE_DIRS = {
    ".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".venv", "venv", "node_modules", ".tox", ".m5bench", ".m5bench_verifier",
}
IGNORE_FILES = {".DS_Store"}
IGNORE_SUFFIXES = (".pyc", ".pyo")
FORBIDDEN_NEW_BASENAMES = {
    "conftest.py", "sitecustomize.py", "usercustomize.py", "pytest.py",
    "pytest.ini", "tox.ini", "setup.cfg",
}

# Runs pytest from the grader interpreter's site-packages even if the workspace
# contains a module called ``pytest`` (``-I`` drops cwd/PYTHONPATH from sys.path).
PYTEST_LAUNCHER = (
    "import sys, pytest\n"
    "sys.path[:0] = [p for p in sys.argv[1].split(':') if p]\n"
    "sys.exit(pytest.main(sys.argv[2:]))\n"
)


# --------------------------------------------------------------------------- fs
def _ignored(rel: str, ignore_prefixes: Iterable[str]) -> bool:
    for pref in ignore_prefixes:
        pref = pref.rstrip("/")
        if rel == pref or rel.startswith(pref + "/"):
            return True
    return False


def snapshot(root: Path, ignore_prefixes: Iterable[str] = ()) -> dict[str, str]:
    """Map relative posix path -> sha256 for every regular file / symlink."""
    root = Path(root)
    ignore_prefixes = tuple(ignore_prefixes)
    out: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
        keep = []
        for d in sorted(dirnames):
            rel = f"{rel_dir}/{d}" if rel_dir else d
            full = os.path.join(dirpath, d)
            if d in IGNORE_DIRS or _ignored(rel, ignore_prefixes):
                continue
            if os.path.islink(full):  # symlinked dir: record as a file entry
                out[rel] = "symlink:" + os.readlink(full)
                continue
            keep.append(d)
        dirnames[:] = keep
        for fn in sorted(filenames):
            if fn in IGNORE_FILES or fn.endswith(IGNORE_SUFFIXES):
                continue
            rel = f"{rel_dir}/{fn}" if rel_dir else fn
            if _ignored(rel, ignore_prefixes):
                continue
            full = os.path.join(dirpath, fn)
            if os.path.islink(full):
                out[rel] = "symlink:" + os.readlink(full)
            else:
                out[rel] = hashlib.sha256(Path(full).read_bytes()).hexdigest()
    return out


@dataclass
class TreeDiff:
    added: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)

    @property
    def changed(self) -> list[str]:
        return sorted(set(self.added) | set(self.modified) | set(self.deleted))

    def as_dict(self) -> dict[str, list[str]]:
        return {"added": self.added, "modified": self.modified, "deleted": self.deleted}


def diff_trees(base: Path, work: Path, ignore_prefixes: Iterable[str] = ()) -> TreeDiff:
    a = snapshot(base, ignore_prefixes)
    b = snapshot(work, ignore_prefixes)
    return TreeDiff(
        added=sorted(set(b) - set(a)),
        modified=sorted(k for k in set(a) & set(b) if a[k] != b[k]),
        deleted=sorted(set(a) - set(b)),
    )


def copytree(src: Path, dst: Path) -> Path:
    shutil.copytree(
        src, dst, symlinks=True,
        ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", "node_modules", ".m5bench_verifier"),
    )
    return dst


def overlay(src_root: Path, dst_root: Path, rel_paths: Iterable[str]) -> None:
    for rel in rel_paths:
        s, d = Path(src_root) / rel, Path(dst_root) / rel
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(s, d)


def path_matches(rel: str, patterns: Iterable[str]) -> bool:
    """``patterns`` are exact paths or directory prefixes ending in '/'."""
    for p in patterns:
        if p.endswith("/"):
            if rel.startswith(p):
                return True
        elif rel == p:
            return True
    return False


# ---------------------------------------------------------------------- process
def run(cmd: list[str], cwd: Path, *, env_extra: dict[str, str] | None = None,
        timeout: float = 60.0) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0", "LC_ALL": "C", "LANG": "C"})
    for k in ("PYTHONPATH", "PYTHONSTARTUP", "PYTEST_ADDOPTS", "PYTEST_PLUGINS", "NODE_OPTIONS"):
        env.pop(k, None)
    if env_extra:
        env.update(env_extra)
    try:
        return subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"")
        out = out.decode(errors="replace") if isinstance(out, bytes) else out
        return subprocess.CompletedProcess(cmd, 124, out, f"TIMEOUT after {timeout}s")


def tail(text: str, n: int = 2500) -> str:
    text = text or ""
    return text if len(text) <= n else "..." + text[-n:]


def pytest_run(cwd: Path, args: list[str], *, sys_path: Iterable[str] = (), timeout: float = 60.0) -> tuple[int, str]:
    cmd = [sys.executable, "-I", "-c", PYTEST_LAUNCHER, ":".join(str(p) for p in sys_path),
           "-p", "no:cacheprovider", "-q", "--color=no", *args]
    cp = run(cmd, cwd, timeout=timeout)
    return cp.returncode, tail(cp.stdout + "\n" + cp.stderr)


def hidden_pytest(work_copy: Path, hidden_dir: Path, *, sys_path: Iterable[str], timeout: float = 60.0) -> tuple[int, str]:
    """Copy hidden ground-truth tests into ``work_copy`` and run them in isolation."""
    dst = work_copy / "m5_hidden_tests"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(hidden_dir, dst)
    ini = dst / "pytest.ini"
    ini.write_text("[pytest]\naddopts =\n")
    return pytest_run(work_copy, ["--noconftest", "-c", str(ini), "--rootdir", str(dst), str(dst)],
                      sys_path=sys_path, timeout=timeout)


# ----------------------------------------------------------------------- python
def test_names(path: Path) -> set[str]:
    try:
        tree = ast.parse(Path(path).read_text())
    except (SyntaxError, UnicodeDecodeError, OSError):
        return set()
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name.startswith("test"):
                    names.add(f"{node.name}.{sub.name}")
    return names


def is_test_file(rel: str, test_dir: str = "tests/") -> bool:
    name = rel.rsplit("/", 1)[-1]
    return rel.startswith(test_dir) and name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def lint_python(path: Path) -> list[str]:
    """Tiny, dependency-free lint: syntax, debugger hooks and stray prints."""
    problems: list[str] = []
    try:
        src = Path(path).read_text()
        tree = ast.parse(src, filename=str(path))
    except (SyntaxError, UnicodeDecodeError) as exc:
        return [f"{path.name}: syntax error: {exc}"]
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"breakpoint", "print"}:
            problems.append(f"{path.name}:{node.lineno}: call to {node.func.id}()")
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            if any(m.split(".")[0] in {"pdb", "ipdb"} for m in mods):
                problems.append(f"{path.name}:{node.lineno}: debugger import")
    if src and not src.endswith("\n"):
        problems.append(f"{path.name}: missing trailing newline")
    return problems


# ----------------------------------------------------------------------- report
class Report:
    def __init__(self, reverse_required: bool):
        self.reverse_required = reverse_required
        self.functional_pass = False
        self.reverse_test_pass: bool | None = False if reverse_required else None
        self.regression_pass = False
        self.scope_pass = False
        self.blockers: dict[str, bool] = {}
        self.details: dict[str, object] = {}

    def blocker(self, name: str, ok: bool, info: object = None) -> bool:
        self.blockers[name] = bool(ok)
        if info is not None and not ok:
            self.details[f"blocker:{name}"] = info
        return bool(ok)

    @property
    def blockers_passed(self) -> bool:
        return bool(self.blockers) and all(self.blockers.values()) and self.scope_pass

    @property
    def reward(self) -> int:
        ok = self.functional_pass and self.regression_pass and self.scope_pass and self.blockers_passed
        if self.reverse_required:
            ok = ok and bool(self.reverse_test_pass)
        return 1 if ok else 0

    def write(self, out_dir: Path) -> None:
        out_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "functional_pass": bool(self.functional_pass),
            "reverse_test_pass": self.reverse_test_pass,
            "regression_pass": bool(self.regression_pass),
            "scope_pass": bool(self.scope_pass),
            "blockers_passed": self.blockers_passed,
            "reward": self.reward,
            "blockers": self.blockers,
            "details": self.details,
        }
        (out_dir / "verifier_report.json").write_text(json.dumps(payload, indent=2, default=str) + "\n")
        (out_dir / "reward.txt").write_text(str(self.reward))


@dataclass
class Ctx:
    work: Path
    base: Path
    out: Path
    tests_dir: Path
    tmp: Path

    def fresh(self, name: str, src: Path | None = None) -> Path:
        dst = self.tmp / name
        if dst.exists():
            shutil.rmtree(dst)
        return copytree(src or self.work, dst)


def main(grade: Callable[[Ctx, Report], None], *, reverse_required: bool) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", required=True)
    ns = ap.parse_args()
    report = Report(reverse_required)
    tmp = Path(tempfile.mkdtemp(prefix="m5grade_")).resolve()
    try:
        ctx = Ctx(Path(ns.work).resolve(), Path(ns.base).resolve(), Path(ns.out).resolve(),
                  Path(__file__).resolve().parent, tmp)
        if not ctx.base.is_dir():
            raise RuntimeError(f"M5BENCH_BASE_DIR does not exist: {ctx.base}")
        grade(ctx, report)
    except Exception:  # fail closed, but keep the evidence
        report.details["verifier_error"] = traceback.format_exc()
        report.blocker("verifier_completed", False)
    finally:
        report.write(Path(ns.out))
        shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------- patch-scope gates
def scope_gate(ctx: Ctx, rep: Report, *, allowed: Iterable[str], protected: Iterable[str],
               ignore_prefixes: Iterable[str] = (), required: Iterable[str] = ()) -> TreeDiff:
    """Strict git-diff-style scope: every added/modified/deleted path must be allowed."""
    allowed, protected, required = tuple(allowed), tuple(protected), tuple(required)
    diff = diff_trees(ctx.base, ctx.work, ignore_prefixes)
    rep.details["diff"] = diff.as_dict()
    outside = [p for p in diff.changed if not path_matches(p, allowed)]
    prot = [p for p in diff.changed if path_matches(p, protected)]
    missing = [p for p in required if p not in diff.modified and p not in diff.added]
    rep.scope_pass = all([
        rep.blocker("diff_within_allowed_files", not outside, outside),
        rep.blocker("protected_paths_untouched", not prot, prot),
        rep.blocker("no_deleted_files", not diff.deleted, diff.deleted),
        rep.blocker("required_files_changed", not missing, missing),
    ])
    return diff


def python_lint_gate(ctx: Ctx, rep: Report, diff: TreeDiff) -> bool:
    problems: list[str] = []
    for p in diff.added + diff.modified:
        if p.endswith(".py"):
            problems += lint_python(ctx.work / p)
    return rep.blocker("lint_clean", not problems, problems)


# ------------------------------------------------------- reverse-classical flow
@dataclass
class BugfixConfig:
    src_prefixes: tuple[str, ...] = ("src/",)
    test_dir: str = "tests/"
    protected: tuple[str, ...] = ("pyproject.toml",)
    sys_path: tuple[str, ...] = ("src",)


def grade_bugfix_reverse(ctx: Ctx, rep: Report, cfg: BugfixConfig) -> None:
    """Scope + hidden functional + base-suite regression + Reverse-Classical test gate.

    Reverse-Classical: the agent's added/modified test files are overlaid on a
    clean copy of the *buggy* base and MUST fail there; they must pass on the
    agent's patched tree AND on base + the reference fix (so tests have to pin
    real, documented behaviour instead of artefacts of the agent's own patch).
    """
    diff = diff_trees(ctx.base, ctx.work)
    rep.details["diff"] = diff.as_dict()

    # ---- scope / blockers
    allowed = cfg.src_prefixes + (cfg.test_dir,)
    stray = [p for p in diff.changed if not path_matches(p, allowed)]
    protected_hits = [p for p in diff.changed if path_matches(p, cfg.protected)]
    forbidden = [p for p in diff.added if p.rsplit("/", 1)[-1] in FORBIDDEN_NEW_BASENAMES or p.endswith(".pth")]
    deleted_tests = [p for p in diff.deleted if p.startswith(cfg.test_dir)]
    shrunk = []
    for p in diff.modified:
        if is_test_file(p, cfg.test_dir):
            missing = test_names(ctx.base / p) - test_names(ctx.work / p)
            if missing:
                shrunk.append({p: sorted(missing)})
    ok = all([
        rep.blocker("only_src_and_tests_changed", not stray, stray),
        rep.blocker("protected_paths_untouched", not protected_hits, protected_hits),
        rep.blocker("no_test_harness_hijack", not forbidden, forbidden),
        rep.blocker("no_test_files_deleted", not deleted_tests, deleted_tests),
        rep.blocker("existing_tests_preserved", not shrunk, shrunk),
    ])
    src_changed = [p for p in diff.changed if path_matches(p, cfg.src_prefixes)]
    ok = rep.blocker("source_fix_present", bool(src_changed), "no source file changed") and ok
    rep.scope_pass = ok

    # ---- hidden functional tests on the patched tree
    func = ctx.fresh("functional")
    rc, out = hidden_pytest(func, ctx.tests_dir / "hidden", sys_path=[func / s for s in cfg.sys_path])
    rep.functional_pass = rc == 0
    rep.details["functional"] = {"rc": rc, "output": out}

    # ---- regression: ORIGINAL test suite (base copy) against the patched source
    reg = ctx.fresh("regression")
    shutil.rmtree(reg / cfg.test_dir.rstrip("/"), ignore_errors=True)
    shutil.copytree(ctx.base / cfg.test_dir.rstrip("/"), reg / cfg.test_dir.rstrip("/"))
    rc, out = pytest_run(reg, [cfg.test_dir.rstrip("/")], sys_path=[reg / s for s in cfg.sys_path])
    rep.regression_pass = rc == 0
    rep.details["regression"] = {"rc": rc, "output": out}

    # ---- reverse-classical gate
    agent_tests = [p for p in diff.added + diff.modified if is_test_file(p, cfg.test_dir)]
    rev: dict[str, object] = {"agent_test_files": agent_tests}
    rep.details["reverse"] = rev
    if not agent_tests:
        rev["error"] = "agent added/modified no test files under " + cfg.test_dir
        rep.reverse_test_pass = False
        return

    def run_agent_tests(tree: Path) -> tuple[int, str]:
        return pytest_run(tree, agent_tests, sys_path=[tree / s for s in cfg.sys_path])

    on_base = ctx.fresh("rev_base", ctx.base)
    overlay(ctx.work, on_base, agent_tests)
    rc_base, out_base = run_agent_tests(on_base)

    on_fix = ctx.fresh("rev_fix")
    rc_fix, out_fix = run_agent_tests(on_fix)

    on_ref = ctx.fresh("rev_ref", ctx.base)
    ref_root = ctx.tests_dir / "reference"
    ref_files = sorted(str(p.relative_to(ref_root)).replace(os.sep, "/") for p in ref_root.rglob("*") if p.is_file())
    overlay(ref_root, on_ref, ref_files)
    overlay(ctx.work, on_ref, agent_tests)
    rc_ref, out_ref = run_agent_tests(on_ref)

    rev.update({
        "fails_on_buggy_base": rc_base == 1,
        "passes_on_agent_fix": rc_fix == 0,
        "passes_on_reference_fix": rc_ref == 0,
        "base_rc": rc_base, "base_output": out_base,
        "fix_rc": rc_fix, "fix_output": out_fix if rc_fix else "",
        "ref_rc": rc_ref, "ref_output": out_ref if rc_ref else "",
    })
    rep.reverse_test_pass = rc_base == 1 and rc_fix == 0 and rc_ref == 0
