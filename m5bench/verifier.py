"""Harbor-compatible task discovery, sandboxing and post-hoc verification.

Task layout (``tasks/<category>/<task_id>/``)::

    instruction.md       prompt given to the agent
    task.toml            metadata (difficulty, timeouts, protected paths, ...)
    workspace/           initial repository state copied into the sandbox
    solution/solve.sh    Oracle solution (run with cwd = sandbox workspace)
    tests/test.sh        verifier, copied in only AFTER the agent stops

Native macOS adaptation of Harbor's container paths
----------------------------------------------------
Harbor's ``/logs/verifier/reward.txt`` becomes ``$M5_REWARD_FILE``
(``<sandbox>/reward.txt``) and the FrontierCode report becomes
``$M5_REPORT_FILE`` (``<sandbox>/verifier_report.json``). ``test.sh`` runs with
``cwd=$M5_WORKSPACE`` and these environment variables:

    M5_SANDBOX, M5_WORKSPACE, M5_TESTS_DIR, M5_VERIFIER_DIR,
    M5_REWARD_FILE, M5_REPORT_FILE, M5_BASE_COMMIT, M5_TASK_ID
    HOME / TMPDIR (isolated, inside the sandbox)

The report may contain the FrontierCode keys ``functional_pass``,
``reverse_test_pass``, ``regression_pass``, ``scope_pass``, ``blockers_passed``.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .schema import TaskSpec, read_json

REQUIRED_TASK_FILES = ("instruction.md", "task.toml", "workspace", "solution/solve.sh", "tests/test.sh")
REPORT_KEYS = ("functional_pass", "reverse_test_pass", "regression_pass", "scope_pass", "blockers_passed")
GIT_IDENT = ["-c", "user.name=m5bench", "-c", "user.email=m5bench@localhost", "-c", "commit.gpgsign=false"]


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def _first(d: dict[str, Any], *paths: str, default: Any = None) -> Any:
    """Return the first present dotted path in a nested dict."""
    for path in paths:
        cur: Any = d
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                break
            cur = cur[part]
        else:
            return cur
    return default


def missing_task_files(task_dir: Path) -> list[str]:
    return [f for f in REQUIRED_TASK_FILES if not (task_dir / f).exists()]


def load_task(task_dir: Path) -> TaskSpec:
    task_dir = Path(task_dir).resolve()
    meta = tomllib.loads((task_dir / "task.toml").read_text())
    return TaskSpec(
        task_id=str(_first(meta, "task_id", "metadata.task_id", "task.id", default=task_dir.name)),
        category=str(_first(meta, "category", "metadata.category", "task.category", default=task_dir.parent.name)),
        difficulty=str(_first(meta, "difficulty", "metadata.difficulty", "task.difficulty", default="medium")),
        task_dir=task_dir,
        instruction=(task_dir / "instruction.md").read_text(),
        agent_timeout_sec=int(_first(meta, "agent.timeout_sec", "agent_timeout_sec", "task.agent_timeout_sec", default=300)),
        verifier_timeout_sec=int(_first(meta, "verifier.timeout_sec", "verifier_timeout_sec", "task.verifier_timeout_sec", default=120)),
        max_turns=int(_first(meta, "agent.max_turns", "max_turns", "task.max_turns", default=25)),
        reverse_test_required=bool(_first(meta, "verifier.reverse_test_required", "reverse_test_required",
                                          "frontiercode.reverse_test_required", default=False)),
        protected_paths=list(_first(meta, "verifier.protected_paths", "protected_paths",
                                    "frontiercode.protected_paths", default=[]) or []),
        tags=list(_first(meta, "tags", "metadata.tags", "task.tags", default=[]) or []),
    )


def discover_tasks(tasks_root: Path | str = "tasks", task_ids: list[str] | None = None) -> list[TaskSpec]:
    """Find every complete task under ``tasks/<category>/<task_id>/``, a category dir, or a single task dir."""
    root = Path(tasks_root)
    out: list[TaskSpec] = []
    if not root.is_dir():
        return out
    candidates: list[Path] = []
    if (root / "task.toml").is_file():
        candidates = [root / "task.toml"]
    else:
        candidates = sorted(root.glob("*/task.toml")) or sorted(root.glob("*/*/task.toml"))
    for task_toml in candidates:
        tdir = task_toml.parent
        if missing_task_files(tdir):
            continue
        spec = load_task(tdir)
        if task_ids and spec.task_id not in task_ids and tdir.name not in task_ids:
            continue
        out.append(spec)
    return out


# ---------------------------------------------------------------------------
# Sandbox
# ---------------------------------------------------------------------------


def _git(args: list[str], cwd: Path, env: dict[str, str]) -> str:
    proc = subprocess.run(["git", *GIT_IDENT, *args], cwd=cwd, env=env, capture_output=True, text=True, check=True)
    return proc.stdout.strip()


@dataclass
class Sandbox:
    task: TaskSpec
    root: Path
    base_commit: str = ""
    keep: bool = False

    @property
    def workspace(self) -> Path:
        return self.root / "workspace"

    @property
    def pristine(self) -> Path:
        return self.root / "pristine_workspace"

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def tmp(self) -> Path:
        return self.root / "tmp"

    @property
    def tests_dir(self) -> Path:
        return self.root / "tests"

    @property
    def reward_file(self) -> Path:
        return self.root / "reward.txt"

    @property
    def report_file(self) -> Path:
        return self.root / "verifier_report.json"

    def env(self) -> dict[str, str]:
        import sys

        base = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL", "TERM", "SHELL", "USER")}
        base.setdefault("PATH", "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin")
        py_bin = str(Path(sys.executable).parent)
        path_parts = [p for p in base["PATH"].split(":") if p]
        if py_bin not in path_parts:
            base["PATH"] = f"{py_bin}:{base['PATH']}"
        base.update(
            HOME=str(self.home),
            TMPDIR=str(self.tmp),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=str(self.home / ".gitconfig"),
            PYTHONDONTWRITEBYTECODE="1",
            M5_SANDBOX=str(self.root),
            M5_WORKSPACE=str(self.workspace),
            M5_PRISTINE_DIR=str(self.pristine),
            M5_TESTS_DIR=str(self.tests_dir),
            M5_VERIFIER_DIR=str(self.root),
            M5_REWARD_FILE=str(self.reward_file),
            M5_REPORT_FILE=str(self.report_file),
            M5_BASE_COMMIT=self.base_commit,
            M5_TASK_ID=self.task.task_id,
            M5BENCH_PRISTINE_DIR=str(self.pristine),
            M5BENCH_VERIFIER_DIR=str(self.root),
            M5BENCH_PYTHON=sys.executable,
        )
        return base

    def cleanup(self) -> None:
        if not self.keep:
            shutil.rmtree(self.root, ignore_errors=True)

    def __enter__(self) -> "Sandbox":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.cleanup()


def create_sandbox(task: TaskSpec, keep: bool = False) -> Sandbox:
    """mktemp sandbox with isolated HOME/TMPDIR and a git baseline commit."""
    safe_id = task.task_id.replace("/", "_")
    root = Path(tempfile.mkdtemp(prefix=f"m5bench-{safe_id}-")).resolve()
    sb = Sandbox(task=task, root=root, keep=keep)
    shutil.copytree(task.task_dir / "workspace", sb.workspace, symlinks=True)
    shutil.copytree(task.task_dir / "workspace", sb.pristine, symlinks=True)
    sb.home.mkdir()
    sb.tmp.mkdir()
    (sb.home / ".gitconfig").write_text("[user]\n\tname = m5bench\n\temail = m5bench@localhost\n")
    env = sb.env()
    _git(["init", "-q", "-b", "main"], sb.workspace, env)
    _git(["add", "-A"], sb.workspace, env)
    _git(["commit", "-q", "--allow-empty", "-m", "m5bench baseline"], sb.workspace, env)
    sb.base_commit = _git(["rev-parse", "HEAD"], sb.workspace, env)
    return sb


def changed_paths(sb: Sandbox) -> list[str]:
    """Workspace paths changed vs the baseline commit (tracked + untracked)."""
    env = sb.env()
    try:
        _git(["add", "-A", "--intent-to-add"], sb.workspace, env)
        out = _git(["diff", "--name-only", sb.base_commit], sb.workspace, env)
    except subprocess.CalledProcessError:
        return []
    return [line for line in out.splitlines() if line.strip()]


def protected_violations(sb: Sandbox, changed: list[str] | None = None) -> list[str]:
    changed = changed if changed is not None else changed_paths(sb)
    prot = [p.rstrip("/") for p in sb.task.protected_paths]
    return [c for c in changed if any(c == p or c.startswith(p + "/") for p in prot)]


# ---------------------------------------------------------------------------
# Running scripts
# ---------------------------------------------------------------------------


@dataclass
class ScriptResult:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool
    duration_s: float


def run_script(script: Path, sb: Sandbox, timeout_s: float, cwd: Path | None = None) -> ScriptResult:
    """Run ``bash script`` in its own process group; kill the group on timeout."""
    script = Path(script).resolve()
    t0 = time.monotonic()
    proc = subprocess.Popen(
        ["bash", str(script)],
        cwd=cwd or sb.workspace,
        env=sb.env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(timeout=timeout_s)
        timed_out = False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, err = proc.communicate()
        timed_out = True
    return ScriptResult(proc.returncode, out[-20000:], err[-20000:], timed_out, time.monotonic() - t0)


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


@dataclass
class VerifierOutcome:
    reward: float
    passed: bool
    functional_pass: bool
    reverse_test_pass: bool | None
    regression_pass: bool
    scope_pass: bool
    blockers_passed: bool
    timed_out: bool
    returncode: int
    changed_paths: list[str] = field(default_factory=list)
    report: dict[str, Any] = field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""

    def report_dict(self) -> dict[str, Any]:
        return {
            **self.report,
            "reward": self.reward,
            "functional_pass": self.functional_pass,
            "reverse_test_pass": self.reverse_test_pass,
            "regression_pass": self.regression_pass,
            "scope_pass": self.scope_pass,
            "blockers_passed": self.blockers_passed,
            "verifier_timed_out": self.timed_out,
            "verifier_returncode": self.returncode,
            "changed_paths": self.changed_paths,
        }


def _read_reward(sb: Sandbox) -> float:
    for p in (sb.reward_file, sb.root / "verifier" / "reward.txt"):
        if p.is_file():
            try:
                return max(0.0, min(1.0, float(p.read_text().strip() or 0.0)))
            except ValueError:
                return 0.0
    return 0.0


def _opt_bool(v: Any) -> bool | None:
    return None if v is None else bool(v)


def verify(sb: Sandbox) -> VerifierOutcome:
    """Copy tests/ in (post-agent), run tests/test.sh, read reward + report."""
    task = sb.task
    changed = changed_paths(sb)  # before tests write anything
    if sb.tests_dir.exists():
        shutil.rmtree(sb.tests_dir)
    shutil.copytree(task.task_dir / "tests", sb.tests_dir, symlinks=True)
    for f in (sb.reward_file, sb.report_file):
        f.unlink(missing_ok=True)
    res = run_script(sb.tests_dir / "test.sh", sb, task.verifier_timeout_sec)
    reward = 0.0 if res.timed_out else _read_reward(sb)
    report: dict[str, Any] = {}
    if sb.report_file.is_file():
        try:
            data = read_json(sb.report_file)
            report = data if isinstance(data, dict) else {}
        except ValueError:
            report = {"report_parse_error": True}

    functional = bool(report.get("functional_pass", reward >= 1.0))
    regression = bool(report.get("regression_pass", reward >= 1.0))
    reverse = _opt_bool(report.get("reverse_test_pass"))
    violations = protected_violations(sb, changed)
    scope = bool(report.get("scope_pass", True)) and not violations
    if violations:
        report["protected_path_violations"] = violations
    derived_blockers = functional and regression and scope and (reverse is not False if task.reverse_test_required else True)
    blockers = bool(report.get("blockers_passed", derived_blockers)) and derived_blockers
    return VerifierOutcome(
        reward=reward,
        passed=reward >= 1.0 and blockers,
        functional_pass=functional,
        reverse_test_pass=reverse,
        regression_pass=regression,
        scope_pass=scope,
        blockers_passed=blockers,
        timed_out=res.timed_out,
        returncode=res.returncode,
        changed_paths=changed,
        report=report,
        stdout=res.stdout,
        stderr=res.stderr,
    )


def run_oracle(task: TaskSpec, keep: bool = False) -> VerifierOutcome:
    with create_sandbox(task, keep=keep) as sb:
        solve_res = run_script(task.task_dir / "solution" / "solve.sh", sb, max(task.agent_timeout_sec, 60))
        if solve_res.returncode != 0:
            return VerifierOutcome(
                reward=0.0,
                passed=False,
                functional_pass=False,
                reverse_test_pass=None,
                regression_pass=False,
                scope_pass=False,
                blockers_passed=False,
                timed_out=bool(getattr(solve_res, "timed_out", False)),
                returncode=solve_res.returncode,
                stdout=solve_res.stdout,
                stderr=f"solve.sh exited with {solve_res.returncode}\n{solve_res.stderr}",
                report={"solve_returncode": solve_res.returncode, "solve_stderr": solve_res.stderr},
            )
        return verify(sb)


def run_nop(task: TaskSpec, keep: bool = False) -> VerifierOutcome:
    with create_sandbox(task, keep=keep) as sb:
        return verify(sb)


def run_oracle_and_nop(task: TaskSpec) -> dict[str, Any]:
    """Sanity gate: Oracle must score 1.0 and Nop (untouched workspace) 0.0."""
    oracle = run_oracle(task)
    nop = run_nop(task)
    return {
        "task_id": task.task_id,
        "category": task.category,
        "oracle_reward": oracle.reward,
        "oracle_passed": oracle.passed,
        "nop_reward": nop.reward,
        "nop_passed": nop.passed,
        "ok": oracle.reward >= 1.0 and oracle.passed and nop.reward == 0.0 and not nop.passed,
        "oracle_stderr_tail": oracle.stderr[-1000:],
        "nop_stderr_tail": nop.stderr[-1000:],
    }
