"""Track C — Harbor-compatible agentic suite with a frozen minimalist agent.

The agent loop is deliberately small and *frozen* (prompt + tools versioned by
``AGENT_VERSION``) so that score differences between arms come from the model /
runtime, not the scaffold. Each trial:

1. creates an ephemeral sandbox (``verifier.create_sandbox``),
2. runs an OpenAI tool-calling loop (bash, read_file, write_file, edit_file,
   glob_grep) with ``reasoning_content`` round-tripped every turn
   (``preserve_thinking``),
3. measures TTFT / decode / cached / reasoning tokens per turn from SSE,
4. copies ``tests/`` in only after the agent stops and runs the verifier,
5. classifies failures with the Terminal-Bench 2.0 taxonomy
   (execution / coherence / verification, plus infrastructure).
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import re
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ..hardware import compute_swap_delta_mb
from ..schema import AgenticTrialResult, FailureClass, ModelSpec, TaskSpec, TurnTelemetry, to_json_dict, write_json
from ..verifier import Sandbox, VerifierOutcome, create_sandbox, verify
from . import (
    HostProbes,
    ServerLike,
    StreamResult,
    TelemetryPoller,
    chat_payload,
    estimate_tokens,
    percentile,
    results_dir,
    stream_chat,
)

AGENT_VERSION = "m5bench-agent-v1"
MAX_TOOL_OUTPUT_CHARS = 12_000
DEFAULT_BASH_TIMEOUT_S = 120
STEP_REPETITION_FAIL_THRESHOLD = 3

SYSTEM_PROMPT = """\
You are an autonomous software engineering agent working in a sandboxed git repository.
Your current working directory is the repository root; all relative paths resolve there.

Rules:
- Use the provided tools to inspect, modify, build and test the code.
- Make minimal, focused changes that fully satisfy the task. Do not modify or delete tests,
  fixtures or files unrelated to the task unless the task explicitly asks for it.
- Verify your work by running the relevant commands or tests before finishing.
- When the task is complete, reply with a short summary and make NO further tool calls.
"""

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": "Run a bash command in the repository root. Returns exit code, stdout and stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The bash command to run."},
                    "timeout_sec": {"type": "integer", "description": "Timeout in seconds (default 120)."},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a UTF-8 text file. Returns numbered lines.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "offset": {"type": "integer", "description": "1-based first line (default 1)."},
                    "limit": {"type": "integer", "description": "Max lines to return (default 400)."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file with the given content.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace an exact string in a file. old_string must be unique unless replace_all is true.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_string": {"type": "string"},
                    "new_string": {"type": "string"},
                    "replace_all": {"type": "boolean"},
                },
                "required": ["path", "old_string", "new_string"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "glob_grep",
            "description": (
                "Find files by glob pattern (e.g. '**/*.py'). If regex is given, return matching lines "
                "as path:line:text instead."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Glob relative to path (default '**/*')."},
                    "regex": {"type": "string"},
                    "path": {"type": "string", "description": "Subdirectory to search (default '.')."},
                },
                "required": ["pattern"],
            },
        },
    },
]

_TOOL_SCHEMAS = {t["function"]["name"]: t["function"]["parameters"] for t in TOOLS}
_JSON_TYPES: dict[str, type | tuple[type, ...]] = {"string": str, "integer": int, "boolean": bool, "number": (int, float)}


# ---------------------------------------------------------------------------
# Tool execution
# ---------------------------------------------------------------------------


class ToolSchemaError(ValueError):
    """The model produced a malformed tool call (counts as a schema error)."""


def parse_tool_call(tc: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Validate name + JSON arguments against the frozen tool schemas."""
    fn = tc.get("function") or {}
    name = fn.get("name") or ""
    if name not in _TOOL_SCHEMAS:
        raise ToolSchemaError(f"unknown tool {name!r}; available: {', '.join(_TOOL_SCHEMAS)}")
    raw = fn.get("arguments")
    if isinstance(raw, dict):
        args = raw
    else:
        try:
            args = json.loads(raw or "{}")
        except (TypeError, ValueError) as exc:
            raise ToolSchemaError(f"arguments for {name} are not valid JSON: {exc}") from exc
    if not isinstance(args, dict):
        raise ToolSchemaError(f"arguments for {name} must be a JSON object")
    schema = _TOOL_SCHEMAS[name]
    for req in schema.get("required", []):
        if req not in args:
            raise ToolSchemaError(f"{name}: missing required argument {req!r}")
    for k, v in args.items():
        prop = schema["properties"].get(k)
        if prop is None:
            raise ToolSchemaError(f"{name}: unexpected argument {k!r}")
        want = _JSON_TYPES.get(prop.get("type", ""))
        if want is not None and (not isinstance(v, want) or (prop["type"] == "integer" and isinstance(v, bool))):
            raise ToolSchemaError(f"{name}: argument {k!r} must be {prop['type']}")
    return name, args


def _truncate(s: str, limit: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    if len(s) <= limit:
        return s
    half = limit // 2
    return f"{s[:half]}\n... [{len(s) - limit} chars truncated] ...\n{s[-half:]}"


class ToolExecutor:
    """Executes tool calls confined to the sandbox workspace."""

    def __init__(self, sb: Sandbox, deadline: float) -> None:
        self.sb = sb
        self.ws = sb.workspace.resolve()
        self.deadline = deadline

    def _path(self, p: str) -> Path:
        cand = Path(p)
        full = (cand if cand.is_absolute() else self.ws / cand).resolve()
        if full != self.ws and self.ws not in full.parents:
            raise PermissionError(f"path escapes workspace: {p}")
        return full

    def run(self, name: str, args: dict[str, Any]) -> str:
        try:
            return getattr(self, f"_t_{name}")(**args)
        except (OSError, PermissionError, ValueError, UnicodeDecodeError) as exc:
            return f"ERROR: {type(exc).__name__}: {exc}"

    def _t_bash(self, command: str, timeout_sec: int | None = None) -> str:
        remaining = max(1.0, self.deadline - time.monotonic())
        timeout = min(float(timeout_sec or DEFAULT_BASH_TIMEOUT_S), remaining)
        agent_env = {k: v for k, v in self.sb.env().items() if not k.startswith(("M5_", "M5BENCH_"))}
        proc = subprocess.Popen(
            ["bash", "-lc", command], cwd=self.ws, env=agent_env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True, start_new_session=True,
        )
        try:
            out, err = proc.communicate(timeout=timeout)
            status = f"exit_code={proc.returncode}"
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            out, err = proc.communicate()
            status = f"TIMEOUT after {timeout:.0f}s"
        return _truncate(f"{status}\n--- stdout ---\n{out}\n--- stderr ---\n{err}")

    def _t_read_file(self, path: str, offset: int = 1, limit: int = 400) -> str:
        lines = self._path(path).read_text().splitlines()
        start = max(1, offset)
        chunk = lines[start - 1 : start - 1 + max(1, limit)]
        body = "\n".join(f"{start + i:6d}\t{line}" for i, line in enumerate(chunk))
        more = len(lines) - (start - 1 + len(chunk))
        return _truncate(body + (f"\n... ({more} more lines)" if more > 0 else ""))

    def _t_write_file(self, path: str, content: str) -> str:
        p = self._path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return f"wrote {len(content)} chars to {p.relative_to(self.ws)}"

    def _t_edit_file(self, path: str, old_string: str, new_string: str, replace_all: bool = False) -> str:
        p = self._path(path)
        text = p.read_text()
        count = text.count(old_string) if old_string else 0
        if count == 0:
            return "ERROR: old_string not found"
        if count > 1 and not replace_all:
            return f"ERROR: old_string occurs {count} times; add context or set replace_all"
        p.write_text(text.replace(old_string, new_string) if replace_all else text.replace(old_string, new_string, 1))
        return f"edited {p.relative_to(self.ws)} ({count if replace_all else 1} replacement(s))"

    def _t_glob_grep(self, pattern: str, regex: str | None = None, path: str = ".") -> str:
        base = self._path(path)
        files = sorted(
            f for f in base.glob(pattern or "**/*")
            if f.is_file() and ".git" not in f.relative_to(self.ws).parts
        )
        if not regex:
            return _truncate("\n".join(str(f.relative_to(self.ws)) for f in files[:500]) or "(no matches)")
        rx = re.compile(regex)
        hits: list[str] = []
        for f in files:
            try:
                for i, line in enumerate(f.read_text().splitlines(), 1):
                    if rx.search(line):
                        hits.append(f"{f.relative_to(self.ws)}:{i}:{line[:300]}")
                        if len(hits) >= 300:
                            break
            except (UnicodeDecodeError, OSError):
                continue
            if len(hits) >= 300:
                break
        return _truncate("\n".join(hits) or "(no matches)")


def tool_signature(name: str, args: dict[str, Any]) -> str:
    return name + ":" + json.dumps(args, sort_keys=True)


# ---------------------------------------------------------------------------
# Failure classification (Terminal-Bench 2.0 taxonomy)
# ---------------------------------------------------------------------------


def classify_failure(
    *,
    passed: bool,
    outcome: VerifierOutcome | None,
    agent_status: str,
    infra_error: str,
    schema_errors: int,
    tool_calls: int,
    step_repetitions: int,
) -> tuple[FailureClass, str]:
    """Map a trial to none / infrastructure / execution / coherence / verification.

    * execution    — could not carry out the plan: exhausted turns/time, step
                     repetition loops, malformed tool calls, hung solutions.
    * coherence    — derailed from the task: broke regressions or touched
                     protected/out-of-scope paths.
    * verification — stopped voluntarily believing it was done while the
                     functional / reverse tests still fail (premature
                     termination, insufficient self-verification).
    """
    if passed:
        return "none", ""
    if infra_error:
        return "infrastructure", infra_error
    if outcome is None:
        return "infrastructure", "verifier did not run"
    if outcome.timed_out:
        return "execution", "verifier timed out (solution hangs or is too slow)"
    if agent_status == "length_loop":
        return "coherence", "repeatedly exhausted per-turn token limit without emitting tool calls or answer"
    if agent_status in ("max_turns", "timeout"):
        extra = f"; {step_repetitions} repeated steps" if step_repetitions else ""
        return "execution", f"agent exhausted its {agent_status.replace('_', ' ')} budget{extra}"
    if step_repetitions >= STEP_REPETITION_FAIL_THRESHOLD:
        return "execution", f"step repetition loop ({step_repetitions} repeated steps)"
    if tool_calls and schema_errors * 2 >= tool_calls:
        return "execution", f"tool-call schema errors ({schema_errors}/{tool_calls})"
    if not outcome.scope_pass:
        return "coherence", "out-of-scope or protected-path modifications"
    if not outcome.regression_pass:
        return "coherence", "regression tests broken by the change"
    if not outcome.functional_pass:
        return "verification", "agent declared completion but functional tests fail"
    if outcome.reverse_test_pass is False:
        return "verification", "reverse test failed (fix not demonstrated by a failing-then-passing test)"
    return "verification", f"verifier reward {outcome.reward:.2f} below pass threshold"


# ---------------------------------------------------------------------------
# Agent loop
# ---------------------------------------------------------------------------


@dataclass
class AgenticConfig:
    trials: int = 1
    reasoning_effort: str | None = None  # None → spec.reasoning_effort
    preserve_thinking: bool | None = None
    max_tokens_per_turn: int = 24_576
    max_turns: int | None = None  # None → task.max_turns
    timeout_override_sec: int | None = None
    max_turns_override: int | None = None
    request_retries: int = 1
    request_timeout_s: float = 1800.0
    poll_interval_s: float = 1.0
    hard_stop_wired_gb: float = 47.5
    keep_sandboxes: bool = False
    swap_abort_mb: float = 512.0
    swap_pressure_abort_mb: float = 8.0
    swap_pressure_wired_gb: float = 45.0
    resume: bool = False
    transport: httpx.AsyncBaseTransport | None = None
    probes: HostProbes = field(default_factory=HostProbes)


def _turn_telemetry(idx: int, r: StreamResult, schema_errors: int, retried: bool) -> TurnTelemetry:
    reasoning = r.reasoning_tokens
    if reasoning is None and r.reasoning_content:
        reasoning = estimate_tokens(r.reasoning_content)
    return TurnTelemetry(
        turn_idx=idx,
        prompt_tokens=r.prompt_tokens,
        cached_tokens=r.cached_tokens,
        completion_tokens=r.completion_tokens,
        reasoning_tokens=reasoning,
        ttft_s=round(r.ttft_s, 4),
        wall_s=round(r.wall_s, 4),
        prefill_tps=round(r.prefill_tps, 2) if r.prefill_tps else None,
        decode_tps=round(r.decode_tps, 2) if r.decode_tps else None,
        finish_reason=r.finish_reason or ("error" if not r.ok else ""),
        tool_calls_count=len(r.tool_calls),
        schema_errors=schema_errors,
        retry_triggered=retried,
    )


def build_initial_messages(task: TaskSpec) -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": task.instruction.strip()},
    ]


async def run_trial(
    server: ServerLike,
    spec: ModelSpec,
    task: TaskSpec,
    trial_idx: int,
    cfg: AgenticConfig,
    client: httpx.AsyncClient,
) -> AgenticTrialResult:
    effort = cfg.reasoning_effort or spec.reasoning_effort
    preserve = spec.preserve_thinking if cfg.preserve_thinking is None else cfg.preserve_thinking
    max_turns = cfg.max_turns_override or cfg.max_turns or task.max_turns
    task_timeout = cfg.timeout_override_sec or task.agent_timeout_sec
    sb = await asyncio.to_thread(create_sandbox, task, cfg.keep_sandboxes)
    t_start = time.monotonic()
    deadline = t_start + task_timeout
    tools = ToolExecutor(sb, deadline)
    messages = build_initial_messages(task)
    turns: list[TurnTelemetry] = []
    schema_errors = 0
    total_tool_calls = 0
    step_reps = 0
    length_truncations = 0
    consecutive_length = 0
    prev_sig: tuple[str, ...] | None = None
    agent_status = "max_turns"
    infra_error = ""
    outcome: VerifierOutcome | None = None

    mem_before = await asyncio.to_thread(cfg.probes.mem)
    panics_before = await asyncio.to_thread(cfg.probes.panics)
    poller = TelemetryPoller(server, cfg.probes, cfg.poll_interval_s, hard_stop_wired_gb=cfg.hard_stop_wired_gb)
    try:
        async with poller:
            for turn_idx in range(max_turns):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    agent_status = "timeout"
                    break
                payload = chat_payload(server.model_id, messages, max_tokens=cfg.max_tokens_per_turn,
                                       reasoning_effort=effort, preserve_thinking=preserve, tools=TOOLS)
                retried = False
                r = await stream_chat(client, payload, timeout_s=min(cfg.request_timeout_s, remaining + 30))
                for _ in range(cfg.request_retries):
                    if r.ok or (r.status_code and r.status_code < 500 and r.status_code != 429):
                        break
                    retried = True
                    await asyncio.sleep(2.0)
                    r = await stream_chat(client, payload, timeout_s=min(cfg.request_timeout_s, remaining + 30))
                if not r.ok:
                    turns.append(_turn_telemetry(turn_idx, r, 0, retried))
                    infra_error = f"model request failed: {r.error}"
                    agent_status = "error"
                    break

                messages.append(r.assistant_message(preserve))
                turn_schema_errors = 0
                sigs: list[str] = []
                for tc in r.tool_calls:
                    total_tool_calls += 1
                    try:
                        name, args = parse_tool_call(tc)
                    except ToolSchemaError as exc:
                        turn_schema_errors += 1
                        out = f"SCHEMA ERROR: {exc}"
                        sigs.append("schema_error:" + str(tc.get("function")))
                    else:
                        sigs.append(tool_signature(name, args))
                        out = await asyncio.to_thread(tools.run, name, args)
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": out})
                schema_errors += turn_schema_errors
                turns.append(_turn_telemetry(turn_idx, r, turn_schema_errors, retried))

                if not r.tool_calls:
                    if r.finish_reason == "length":
                        length_truncations += 1
                        consecutive_length += 1
                        if consecutive_length >= 3:
                            agent_status = "length_loop"
                            break
                        messages.append({
                            "role": "user",
                            "content": (
                                "Your previous response reached the per-turn token limit before emitting a tool call "
                                "or final answer. Summarize your next step concisely and emit your next tool call or final answer now."
                            ),
                        })
                        continue
                    agent_status = "finished"
                    break
                consecutive_length = 0
                sig = tuple(sigs)
                if sig == prev_sig:
                    step_reps += 1
                prev_sig = sig
            else:
                agent_status = "max_turns"
            if agent_status == "max_turns" and time.monotonic() > deadline:
                agent_status = "timeout"
    finally:
        agent_wall = time.monotonic() - t_start
        try:
            if not infra_error:
                outcome = await asyncio.to_thread(verify, sb)
        except Exception as exc:  # noqa: BLE001
            infra_error = f"verifier crashed: {exc}"
        await asyncio.to_thread(sb.cleanup)

    mem_after = await asyncio.to_thread(cfg.probes.mem)
    panics_after = await asyncio.to_thread(cfg.probes.panics)
    passed = bool(outcome and outcome.passed)
    failure_class, failure_detail = classify_failure(
        passed=passed, outcome=outcome, agent_status=agent_status, infra_error=infra_error,
        schema_errors=schema_errors, tool_calls=total_tool_calls, step_repetitions=step_reps,
    )
    ttfts = [t.ttft_s for t in turns if t.finish_reason != "error"]
    decodes = [t.decode_tps for t in turns if t.decode_tps]
    report = outcome.report_dict() if outcome else {}
    report.update(
        agent_status=agent_status,
        agent_version=AGENT_VERSION,
        agent_wall_s=round(agent_wall, 2),
        tool_calls=total_tool_calls,
        length_truncations=length_truncations,
        pressure_level_peak=poller.peaks.pressure_level_peak,
        vm_pressure_after=mem_after.vm_pressure,
    )
    return AgenticTrialResult(
        model_id=spec.id,
        task_id=task.task_id,
        category=task.category,
        trial_idx=trial_idx,
        reasoning_effort=effort,
        reward=outcome.reward if outcome else 0.0,
        passed=passed,
        blockers_passed=bool(outcome and outcome.blockers_passed),
        functional_pass=bool(outcome and outcome.functional_pass),
        reverse_test_pass=outcome.reverse_test_pass if outcome else None,
        regression_pass=bool(outcome and outcome.regression_pass),
        scope_pass=bool(outcome and outcome.scope_pass),
        # "Clean" pass: no malformed tool calls, no retries, no repeated steps.
        first_try_pass=passed and schema_errors == 0 and step_reps == 0 and not any(t.retry_triggered for t in turns),
        failure_class=failure_class,
        failure_detail=failure_detail,
        wall_s=round(agent_wall, 3),
        turns_used=len(turns),
        total_prompt_tokens=sum(t.prompt_tokens for t in turns),
        total_cached_tokens=sum(t.cached_tokens for t in turns),
        total_completion_tokens=sum(t.completion_tokens for t in turns),
        total_reasoning_tokens=sum(t.reasoning_tokens or 0 for t in turns),
        ttft_p50_s=round(percentile(ttfts, 50), 4),
        ttft_p95_s=round(percentile(ttfts, 95), 4),
        decode_tps_median=round(percentile(decodes, 50), 2),
        decode_tps_p95_low=round(percentile(decodes, 5), 2),
        schema_error_count=schema_errors,
        step_repetition_count=step_reps,
        peak_wired_gb=round(poller.peaks.peak_wired_gb, 2),
        swap_delta_mb=compute_swap_delta_mb(mem_before, mem_after),
        panics_delta=max(0, panics_after - panics_before),
        turns=turns,
        verifier_report=report,
    )


def _atomic_write_json(path: Path, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(to_json_dict(obj), indent=2) + "\n")
            fh.flush()
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _coerce_dc(cls: type, raw: dict[str, Any]) -> Any:
    allowed = {f.name for f in dataclasses.fields(cls)}
    return cls(**{k: v for k, v in raw.items() if k in allowed})


def _load_checkpoint_trials(path: Path) -> list[AgenticTrialResult]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    out: list[AgenticTrialResult] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        raw = dict(item)
        raw["turns"] = [_coerce_dc(TurnTelemetry, t) for t in (raw.get("turns") or []) if isinstance(t, dict)]
        try:
            out.append(_coerce_dc(AgenticTrialResult, raw))
        except TypeError:
            continue
    return out


async def run_agentic_suite(
    server: ServerLike,
    spec: ModelSpec,
    tasks: list[TaskSpec],
    cfg: AgenticConfig,
    log: Any = print,
    *,
    checkpoint_path: Path | None = None,
) -> list[AgenticTrialResult]:
    results: list[AgenticTrialResult] = (
        _load_checkpoint_trials(checkpoint_path) if (cfg.resume and checkpoint_path is not None) else []
    )
    done_keys = {(r.task_id, r.trial_idx) for r in results}
    if done_keys:
        log(f"[agentic] resuming with {len(done_keys)} completed trial(s) from {checkpoint_path}")
    async with httpx.AsyncClient(base_url=server.base_url, transport=cfg.transport, timeout=cfg.request_timeout_s) as client:
        for task in tasks:
            for trial in range(cfg.trials):
                if (task.task_id, trial) in done_keys:
                    log(f"[agentic] {task.task_id}#{trial}: skipped (already in checkpoint)")
                    continue
                res = await run_trial(server, spec, task, trial, cfg, client)
                results.append(res)
                done_keys.add((res.task_id, res.trial_idx))
                if checkpoint_path is not None:
                    _atomic_write_json(checkpoint_path, results)
                log(
                    f"[agentic] {task.task_id}#{trial}: reward={res.reward:.2f} passed={res.passed} "
                    f"turns={res.turns_used} class={res.failure_class} wall={res.wall_s:.0f}s "
                    f"reasoning_tok={res.total_reasoning_tokens} swapΔ={res.swap_delta_mb}"
                )
                if res.panics_delta > 0:
                    log("[agentic] kernel panic detected — aborting suite")
                    return results
                vr = res.verifier_report or {}
                vm_pressure = str(vr.get("vm_pressure_after") or "normal").lower()
                peak_pressure = str(vr.get("pressure_level_peak") or "normal").lower()
                under_pressure = (
                    vm_pressure not in ("normal", "ok", "")
                    or peak_pressure not in ("normal", "ok", "")
                    or res.peak_wired_gb >= cfg.swap_pressure_wired_gb
                )
                if res.swap_delta_mb > cfg.swap_abort_mb:
                    log(f"[agentic] swap growth {res.swap_delta_mb:.2f} MB > {cfg.swap_abort_mb:.2f} MB — aborting suite")
                    return results
                if res.swap_delta_mb > cfg.swap_pressure_abort_mb and under_pressure:
                    log(
                        f"[agentic] swap growth {res.swap_delta_mb:.2f} MB > {cfg.swap_pressure_abort_mb:.2f} MB "
                        f"under pressure (wired={res.peak_wired_gb:.2f}GB, vm={vm_pressure}, omlx={peak_pressure}) — aborting suite"
                    )
                    return results
                if res.swap_delta_mb > 0:
                    log(
                        f"[agentic] benign OS background swap tick {res.swap_delta_mb:.2f} MB "
                        f"(wired={res.peak_wired_gb:.2f}GB, vm={vm_pressure}, omlx={peak_pressure}) (continuing)"
                    )
                if cfg.hard_stop_wired_gb is not None and res.peak_wired_gb >= cfg.hard_stop_wired_gb:
                    log(f"[agentic] wired {res.peak_wired_gb:.2f} GB >= {cfg.hard_stop_wired_gb} — aborting suite")
                    return results
    return results


def run_agentic_track(
    spec: ModelSpec,
    tasks: list[TaskSpec],
    cfg: AgenticConfig | None = None,
    *,
    server: ServerLike | None = None,
    port: int = 8099,
    base_dir: Path | None = None,
    results_root: Path | str = "results",
    log: Any = print,
) -> list[AgenticTrialResult]:
    from ..server import DEFAULT_BASE_DIR, OMLXServerManager

    cfg = cfg or AgenticConfig()
    out = results_dir(spec.id, results_root) / "agentic.json"
    if server is not None:
        results = asyncio.run(run_agentic_suite(server, spec, tasks, cfg, log=log, checkpoint_path=out))
    else:
        mgr = OMLXServerManager(spec, port=port, base_dir=Path(base_dir or DEFAULT_BASE_DIR) / f"{spec.id}-agentic")
        with mgr:
            results = asyncio.run(run_agentic_suite(mgr, spec, tasks, cfg, log=log, checkpoint_path=out))
    _atomic_write_json(out, results)
    n_pass = sum(r.passed for r in results)
    log(f"[agentic] pass@1 {n_pass}/{len(results)} → {out}")
    return results
