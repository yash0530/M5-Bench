"""Mock end-to-end tests for Tracks A/B/C (no oMLX server, no real host probes)."""
from __future__ import annotations

import asyncio
import json
import re
import textwrap
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest

from m5bench.hardware import MemSnapshot
from m5bench.schema import ConcurrencyPoint, ModelSpec, read_json
from m5bench.server import LogEvents
from m5bench.tracks import HostProbes, StreamResult, TelemetryPoller, percentile, stream_chat
from m5bench.tracks import agentic as ag
from m5bench.tracks import concurrency as cc
from m5bench.tracks import context as cx
from m5bench.verifier import discover_tasks

SPEC = ModelSpec(id="mock-model", repo_id="r/mock", model_path="/tmp/none")


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


def sse(chunks: list[dict[str, Any]]) -> bytes:
    return b"".join(f"data: {json.dumps(c)}\n\n".encode() for c in chunks) + b"data: [DONE]\n\n"


def completion_stream(content: str = "", reasoning: str = "", tool_calls: list[dict[str, Any]] | None = None,
                      prompt_tokens: int = 100, cached: int = 0, completion: int = 20,
                      reasoning_tokens: int | None = 5, finish: str = "stop") -> bytes:
    chunks: list[dict[str, Any]] = []
    if reasoning:
        chunks.append({"choices": [{"index": 0, "delta": {"reasoning_content": reasoning}}]})
    if content:
        mid = len(content) // 2
        chunks.append({"choices": [{"index": 0, "delta": {"content": content[:mid]}}]})
        chunks.append({"choices": [{"index": 0, "delta": {"content": content[mid:]}}]})
    for i, tc in enumerate(tool_calls or []):
        args = tc["arguments"] if isinstance(tc["arguments"], str) else json.dumps(tc["arguments"])
        half = len(args) // 2
        chunks.append({"choices": [{"index": 0, "delta": {"tool_calls": [
            {"index": i, "id": f"call_{i}", "type": "function", "function": {"name": tc["name"], "arguments": args[:half]}}]}}]})
        chunks.append({"choices": [{"index": 0, "delta": {"tool_calls": [
            {"index": i, "function": {"arguments": args[half:]}}]}}]})
    chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls" if tool_calls else finish}]})
    usage: dict[str, Any] = {"prompt_tokens": prompt_tokens, "completion_tokens": completion,
                             "total_tokens": prompt_tokens + completion,
                             "prompt_tokens_details": {"cached_tokens": cached}}
    if reasoning_tokens is not None:
        usage["completion_tokens_details"] = {"reasoning_tokens": reasoning_tokens}
    chunks.append({"choices": [], "usage": usage})
    return sse(chunks)


def sse_response(body: bytes) -> httpx.Response:
    return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})


class FakeServer:
    model_id = SPEC.id
    base_url = "http://mock"

    def __init__(self, pressure: str = "ok", evictions_per_call: int = 0) -> None:
        self.calls: list[str] = []
        self.counters = {"hot_cache_evictions": 0, "hot_cache_hits": 0, "loads": 0}
        self.pressure = pressure
        self.evictions_per_call = evictions_per_call
        self.log_events = LogEvents()

    def get_admin_stats(self) -> dict[str, Any]:
        self.calls.append("stats")
        self.counters["hot_cache_evictions"] += self.evictions_per_call
        self.counters["hot_cache_hits"] += 3
        return {"runtime_cache": {"models": [{"id": self.model_id, **self.counters,
                                              "hot_cache_size_bytes": 1024, "hot_cache_max_bytes": 2 * 1024**3}]}}

    def get_admin_activity(self) -> dict[str, Any]:
        return {"active_models": {"model_memory_used": 31 * 1024**3,
                                  "memory_pressure": {"enabled": True, "current_bytes": 32 * 1024**3,
                                                      "pressure_level": self.pressure}}}

    def clear_hot_cache(self) -> dict[str, Any]:
        self.calls.append("clear_hot")
        return {"status": "ok"}

    def clear_ssd_cache(self) -> dict[str, Any]:
        self.calls.append("clear_ssd")
        return {"status": "ok"}

    def log_offset(self) -> int:
        return 0

    def scan_log_since(self, offset: int) -> LogEvents:
        return self.log_events


def fake_probes(wired: Callable[[], float] | float = 30.0, swap: Callable[[], float] | float = 100.0) -> HostProbes:
    def mem() -> MemSnapshot:
        w = wired() if callable(wired) else wired
        s = swap() if callable(swap) else swap
        return MemSnapshot(ts=0, wired_gb=w, free_gb=8.0, active_gb=10, inactive_gb=5, compressed_gb=0.5,
                           swap_used_mb=s, swap_total_mb=1024)
    return HostProbes(mem=mem, panics=lambda: 0)


# ---------------------------------------------------------------------------
# Shared streaming helpers
# ---------------------------------------------------------------------------


def test_percentile():
    assert percentile([], 50) == 0.0
    assert percentile([3.0], 99) == 3.0
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([1, 2, 3, 4, 5], 95) == pytest.approx(4.8)


def test_stream_chat_parses_sse_and_tool_calls():
    body = completion_stream(content="hello world", reasoning="think hard",
                             tool_calls=[{"name": "bash", "arguments": {"command": "ls -la"}}],
                             prompt_tokens=1000, cached=900, completion=50, reasoning_tokens=12)

    async def go() -> StreamResult:
        async with httpx.AsyncClient(base_url="http://m", transport=httpx.MockTransport(lambda r: sse_response(body))) as c:
            return await stream_chat(c, {"model": "x", "messages": []})

    r = asyncio.run(go())
    assert r.ok and r.content == "hello world" and r.reasoning_content == "think hard"
    assert r.tool_calls[0]["function"] == {"name": "bash", "arguments": json.dumps({"command": "ls -la"})}
    assert (r.prompt_tokens, r.cached_tokens, r.completion_tokens, r.reasoning_tokens) == (1000, 900, 50, 12)
    assert r.cached_frac == pytest.approx(0.9) and r.ttft_s > 0
    msg = r.assistant_message(preserve_thinking=True)
    assert msg["reasoning_content"] == "think hard" and msg["tool_calls"]
    assert "reasoning_content" not in r.assistant_message(preserve_thinking=False)


def test_stream_chat_http_error_never_raises():
    async def go() -> StreamResult:
        t = httpx.MockTransport(lambda r: httpx.Response(503, text="overloaded"))
        async with httpx.AsyncClient(base_url="http://m", transport=t) as c:
            return await stream_chat(c, {"model": "x", "messages": []})

    r = asyncio.run(go())
    assert not r.ok and r.status_code == 503 and "overloaded" in r.error


def test_poller_tracks_peaks_and_trips():
    async def go() -> TelemetryPoller:
        vals = iter([40.0, 46.0, 48.0, 48.0, 48.0, 48.0, 48.0])
        p = TelemetryPoller(FakeServer(pressure="soft"), fake_probes(wired=lambda: next(vals, 48.0)),
                            interval_s=0.01, hard_stop_wired_gb=47.5)
        async with p:
            await asyncio.wait_for(p.tripped.wait(), timeout=2)
        return p

    p = asyncio.run(go())
    assert p.peaks.peak_wired_gb == 48.0 and p.peaks.pressure_level_peak == "soft"
    assert p.peaks.peak_omlx_footprint_gb == pytest.approx(32.0)
    assert "hard_stop_wired_gb" in p.trip_reason


# ---------------------------------------------------------------------------
# Track A — concurrency
# ---------------------------------------------------------------------------


def test_prompt_builders_deterministic():
    a, b = cc.build_shared_prefix(3000, seed=1), cc.build_shared_prefix(3000, seed=1)
    assert a == b and len(a) / 3.6 >= 3000
    assert cc.build_shared_prefix(3000, seed=2) != a
    s0, s1 = cc.build_agent_suffix(0, 500), cc.build_agent_suffix(1, 500)
    assert s0 != s1 and "Subagent 0" in s0 and s0 == cc.build_agent_suffix(0, 500)


def _concurrency_handler(record: list[dict[str, Any]], in_flight: dict[str, int]):
    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        record.append(body)
        msgs = body["messages"]
        prompt = sum(len(m.get("content") or "") for m in msgs) // 4
        in_flight["now"] += 1
        in_flight["max"] = max(in_flight["max"], in_flight["now"])
        await asyncio.sleep(0.02)  # let siblings overlap
        in_flight["now"] -= 1
        if body["max_tokens"] == 1:  # prefix warm-up
            return sse_response(completion_stream(content="OK", prompt_tokens=prompt, completion=1))
        turn2 = len(msgs) > 2
        cached = int(prompt * 0.95) if turn2 else int(prompt * 0.8)
        return sse_response(completion_stream(content="- plan step one\n- plan step two", reasoning="hmm",
                                              prompt_tokens=prompt, cached=cached, completion=40))
    return handler


def test_concurrency_sweep_mock(tmp_path):
    record: list[dict[str, Any]] = []
    in_flight = {"now": 0, "max": 0}
    server = FakeServer()
    cfg = cc.ConcurrencyConfig(ns=[1, 2, 4], prefix_tokens=2000, suffix_tokens=300, poll_interval_s=0.01,
                               transport=httpx.MockTransport(_concurrency_handler(record, in_flight)),
                               probes=fake_probes())
    points = asyncio.run(cc.run_concurrency_sweep(server, SPEC, cfg, log=lambda *_: None))

    assert [p.n_concurrent for p in points] == [1, 2, 4]
    assert in_flight["max"] == 4  # N requests truly in flight together
    for p in points:
        assert isinstance(p, ConcurrencyPoint)
        assert p.all_ok and p.ok_count == p.n_concurrent and not p.errors
        assert p.turn2_cached_frac_mean == pytest.approx(0.95, abs=0.01)
        assert p.hot_cache_evictions == 0 and p.hot_cache_hits == 3
        assert p.pressure_level_peak == "normal" and p.swap_delta_mb == 0 and p.panics_delta == 0
        assert p.peak_wired_gb == 30.0 and p.peak_omlx_footprint_gb == 32.0
        assert p.aggregate_decode_tps > 0 and p.turn2_ttft_p99_s >= p.turn2_ttft_p50_s
    assert server.calls.count("clear_hot") == 3 and server.calls.count("clear_ssd") == 3
    assert cc.max_subagents_no_purge(points) == 4

    # Turn 2 carries the agent's own Turn-1 answer with reasoning round-tripped.
    t2 = [b for b in record if len(b["messages"]) == 4]
    assert len(t2) == 1 + 2 + 4
    assert all(b["messages"][2]["reasoning_content"] == "hmm" for b in t2)
    assert all(b["stream"] and b["reasoning_effort"] == SPEC.reasoning_effort for b in record)
    # every agent shares the exact same system prefix
    assert len({b["messages"][0]["content"] for b in record}) == 1


def test_concurrency_stops_on_swap_and_flags_evictions():
    swap = {"v": 100.0}

    def swap_fn() -> float:
        swap["v"] += 1.0  # grows every snapshot
        return swap["v"]

    server = FakeServer(evictions_per_call=2)
    cfg = cc.ConcurrencyConfig(ns=[1, 2, 3], prefix_tokens=500, suffix_tokens=100, poll_interval_s=0.01,
                               transport=httpx.MockTransport(_concurrency_handler([], {"now": 0, "max": 0})),
                               probes=fake_probes(swap=swap_fn))
    points = asyncio.run(cc.run_concurrency_sweep(server, SPEC, cfg, log=lambda *_: None))
    assert len(points) == 1  # stopped after first swap growth
    assert points[0].swap_delta_mb > 0 and points[0].hot_cache_evictions == 2
    assert cc.max_subagents_no_purge(points) == 0


def test_max_subagents_contiguous():
    def pt(n: int, ok: bool, size: str = "2GB") -> ConcurrencyPoint:
        base = dict(model_id="m", prompt_prefix_tokens=1, hot_cache_max_size=size, ok_count=n, hot_cache_hits=0,
                    hot_cache_promotions=0, hot_cache_size_bytes=0, hot_cache_max_bytes=0, ssd_evictions=0,
                    ssd_loads=0, ssd_saves=0, ssd_write_drops=0, ssd_inline_write_fallbacks=0,
                    gdn_checkpoint_loads=0, gdn_checkpoint_walkbacks=0, pressure_shrink_events=0, mtp_parked=False,
                    turn1_ttft_p50_s=0, turn1_ttft_p95_s=0, turn2_ttft_p50_s=0, turn2_ttft_p95_s=0,
                    turn2_ttft_p99_s=0, turn2_cached_frac_mean=0, per_agent_decode_tps_mean=0,
                    aggregate_decode_tps=0, peak_wired_gb=0, peak_omlx_footprint_gb=0, swap_delta_mb=0,
                    panics_delta=0, pressure_level_peak="normal")
        return ConcurrencyPoint(n_concurrent=n, all_ok=True, hot_cache_evictions=0 if ok else 5, **base)

    pts = [pt(1, True), pt(2, True), pt(4, False), pt(6, True), pt(1, True, "8GB"), pt(8, True, "8GB")]
    assert cc.max_subagents_no_purge(pts, "2GB") == 2  # N=6 passing after a failure does not count
    assert cc.max_subagents_no_purge(pts, "8GB") == 8


# ---------------------------------------------------------------------------
# Track B — context
# ---------------------------------------------------------------------------


def test_haystack_needles_deterministic():
    doc, needles = cx.build_haystack(5000, seed=7)
    doc2, needles2 = cx.build_haystack(5000, seed=7)
    assert doc == doc2 and needles == needles2 and len(needles) == 3
    positions = [doc.index(n.code) for n in needles]
    assert positions == sorted(positions)  # 15% / 50% / 85%
    assert all(n.sentence in doc for n in needles)
    assert cx.score_recall(f"x: {needles[0].code}\ny: {needles[2].code.lower()}", needles) == [needles[0].code, needles[2].code]
    assert cx.projected_wired_gb([(0, 30.0), (1000, 31.0)], 3000) == pytest.approx(33.0)
    assert cx.projected_wired_gb([(0, 30.0)], 3000) is None


class ContextSim:
    """Echoes the planted codes; wired memory grows with the last prompt size."""

    def __init__(self, gb_per_1k_tokens: float = 1.0) -> None:
        self.tokens = 0
        self.gb_per_1k = gb_per_1k_tokens

    def wired(self) -> float:
        return 30.0 + self.tokens / 1000 * self.gb_per_1k

    async def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        msgs = body["messages"]
        prompt = sum(len(m.get("content") or "") for m in msgs) // 4
        self.tokens = prompt
        await asyncio.sleep(0.02)
        if len(msgs) == 2:
            codes = re.findall(r"code for the (\S+) service is ([A-Z]+-\d{4})", msgs[1]["content"])
            answer = "\n".join(f"{s}: {c}" for s, c in codes)
            return sse_response(completion_stream(content=answer, prompt_tokens=prompt, cached=0, completion=30))
        return sse_response(completion_stream(content="CODE", prompt_tokens=prompt, cached=int(prompt * 0.98),
                                              completion=10))


def test_context_sweep_mock(tmp_path):
    sim = ContextSim(gb_per_1k_tokens=0.001)
    server = FakeServer()
    cfg = cx.ContextConfig(depths=[2000, 4000, 6000], poll_interval_s=0.01,
                           transport=httpx.MockTransport(sim.handler), probes=fake_probes(wired=sim.wired))
    points = asyncio.run(cx.run_context_sweep(server, SPEC, cfg, log=lambda *_: None))
    assert [p.label for p in points] == ["2K", "4K", "6K"]
    for p in points:
        assert p.ok and p.recall_hits == 3 and p.stopped_reason == ""
        assert p.warm_cached_frac == pytest.approx(0.98, abs=0.01) and p.cold_prefill_tps > 0
        assert p.actual_prompt_tokens > 0
    assert points[0].decode_retention_vs_64k == 1.0
    assert cx.max_healthy_context(points)[1] == "6K"
    # chars/token recalibration keeps later depths near target (mock tokenizer = 4 chars/token)
    assert points[-1].actual_prompt_tokens == pytest.approx(6000, rel=0.1)


def test_context_stops_on_projected_wired():
    sim = ContextSim(gb_per_1k_tokens=1.0)  # 30 GB + 1 GB per 1K tokens
    cfg = cx.ContextConfig(depths=[2000, 4000, 6000, 8000], hard_stop_wired_gb=35.5, poll_interval_s=0.01,
                           transport=httpx.MockTransport(sim.handler), probes=fake_probes(wired=sim.wired))
    points = asyncio.run(cx.run_context_sweep(FakeServer(), SPEC, cfg, log=lambda *_: None))
    assert [p.ok for p in points] == [True, True, False]
    assert points[-1].stopped_reason.startswith("projected_wired_gb")
    assert points[-1].actual_prompt_tokens == 0  # never sent
    assert cx.max_healthy_context(points)[1] == "4K"


def test_context_watchdog_cancels_inflight():
    class SlowSim(ContextSim):
        async def handler(self, request: httpx.Request) -> httpx.Response:
            self.tokens = 50_000  # wired jumps to 80 GB immediately
            await asyncio.sleep(5)
            return await super().handler(request)

    sim = SlowSim()
    cfg = cx.ContextConfig(depths=[2000, 4000], hard_stop_wired_gb=47.5, poll_interval_s=0.01,
                           transport=httpx.MockTransport(sim.handler), probes=fake_probes(wired=sim.wired))
    points = asyncio.run(asyncio.wait_for(cx.run_context_sweep(FakeServer(), SPEC, cfg, log=lambda *_: None), 3))
    assert len(points) == 1 and not points[0].ok
    assert points[0].stopped_reason.startswith("hard_stop_wired_gb")


# ---------------------------------------------------------------------------
# Track C — agentic
# ---------------------------------------------------------------------------


def make_task(root: Path, max_turns: int = 6) -> Path:
    tdir = root / "bugfix" / "fix-add"
    for d in ("workspace", "solution", "tests"):
        (tdir / d).mkdir(parents=True)
    (tdir / "instruction.md").write_text("Fix `add` in calc.py so that add(2, 3) == 5.\n")
    (tdir / "task.toml").write_text(f"[metadata]\ndifficulty='easy'\n[agent]\ntimeout_sec=60\nmax_turns={max_turns}\n"
                                    "[verifier]\ntimeout_sec=30\nprotected_paths=['tests_data']\n")
    (tdir / "workspace" / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (tdir / "solution" / "solve.sh").write_text("sed -i '' 's/a - b/a + b/' calc.py\n")
    (tdir / "tests" / "test.sh").write_text(textwrap.dedent("""\
        cd "$M5_WORKSPACE"
        if python3 -c 'import calc; assert calc.add(2, 3) == 5' 2>/dev/null; then F=true; R=1; else F=false; R=0; fi
        echo "$R" > "$M5_REWARD_FILE"
        printf '{"functional_pass": %s, "regression_pass": true, "scope_pass": true}' "$F" > "$M5_REPORT_FILE"
    """))
    return root


class ScriptedAgent:
    """Replays a fixed sequence of assistant turns and records requests."""

    def __init__(self, turns: list[dict[str, Any]]) -> None:
        self.turns = turns
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        step = self.turns[min(len(self.requests) - 1, len(self.turns) - 1)]
        return sse_response(completion_stream(prompt_tokens=500 + 100 * len(self.requests),
                                              cached=400 + 100 * len(self.requests), completion=60, **step))


def _run_agent(tmp_path: Path, turns: list[dict[str, Any]], max_turns: int = 6):
    tasks = discover_tasks(make_task(tmp_path / "tasks", max_turns))
    agent = ScriptedAgent(turns)
    cfg = ag.AgenticConfig(transport=httpx.MockTransport(agent.handler), probes=fake_probes(), poll_interval_s=0.01)
    results = asyncio.run(ag.run_agentic_suite(FakeServer(), SPEC, tasks, cfg, log=lambda *_: None))
    return results, agent


def test_agentic_success_with_reasoning_roundtrip(tmp_path):
    turns = [
        {"reasoning": "inspect first", "tool_calls": [{"name": "read_file", "arguments": {"path": "calc.py"}}]},
        {"reasoning": "fix it", "tool_calls": [{"name": "edit_file", "arguments":
                                                {"path": "calc.py", "old_string": "a - b", "new_string": "a + b"}}]},
        {"reasoning": "verify", "tool_calls": [{"name": "bash", "arguments":
                                                {"command": "python3 -c 'import calc; print(calc.add(2,3))'"}}]},
        {"reasoning": "done", "content": "Fixed add()."},
    ]
    results, agent = _run_agent(tmp_path, turns)
    (r,) = results
    assert r.passed and r.reward == 1.0 and r.failure_class == "none" and r.first_try_pass
    assert r.functional_pass and r.blockers_passed and r.scope_pass
    assert r.turns_used == 4 and r.schema_error_count == 0 and r.step_repetition_count == 0
    assert r.total_reasoning_tokens == 20 and r.total_cached_tokens > 0
    assert r.verifier_report["agent_status"] == "finished" and r.verifier_report["changed_paths"] == ["calc.py"]
    assert r.ttft_p50_s > 0 and len(r.turns) == 4

    last = agent.requests[-1]
    assistants = [m for m in last["messages"] if m["role"] == "assistant"]
    assert [m["reasoning_content"] for m in assistants] == ["inspect first", "fix it", "verify"]
    tool_msgs = [m for m in last["messages"] if m["role"] == "tool"]
    assert "return a - b" in tool_msgs[0]["content"] and "exit_code=0" in tool_msgs[2]["content"]
    assert "5" in tool_msgs[2]["content"]
    assert last["chat_template_kwargs"] == {"preserve_thinking": True}
    assert [t["function"]["name"] for t in last["tools"]] == ["bash", "read_file", "write_file", "edit_file", "glob_grep"]


def test_agentic_schema_errors_and_premature_stop(tmp_path):
    turns = [
        {"tool_calls": [{"name": "edit_file", "arguments": "{not json"}]},
        {"tool_calls": [{"name": "nuke", "arguments": {}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "../../etc/passwd"}}]},
        {"content": "All done!"},
    ]
    results, agent = _run_agent(tmp_path, turns)
    (r,) = results
    assert not r.passed and r.reward == 0.0
    assert r.schema_error_count == 2 and not r.first_try_pass
    assert r.failure_class == "execution"  # 2 schema errors out of 3 tool calls
    tool_msgs = [m["content"] for m in agent.requests[-1]["messages"] if m["role"] == "tool"]
    assert tool_msgs[0].startswith("SCHEMA ERROR") and "unknown tool" in tool_msgs[1]
    assert "escapes workspace" in tool_msgs[2]


def test_agentic_step_repetition_hits_max_turns(tmp_path):
    turns = [{"tool_calls": [{"name": "bash", "arguments": {"command": "ls"}}]}]
    results, _ = _run_agent(tmp_path, turns, max_turns=5)
    (r,) = results
    assert r.turns_used == 5 and r.step_repetition_count == 4
    assert r.failure_class == "execution" and "max turns" in r.failure_detail


def test_classify_failure_taxonomy():
    from m5bench.verifier import VerifierOutcome

    def oc(**kw: Any) -> VerifierOutcome:
        base = dict(reward=0.0, passed=False, functional_pass=False, reverse_test_pass=None, regression_pass=True,
                    scope_pass=True, blockers_passed=False, timed_out=False, returncode=0)
        base.update(kw)
        return VerifierOutcome(**base)

    common = dict(passed=False, agent_status="finished", infra_error="", schema_errors=0, tool_calls=5, step_repetitions=0)
    assert ag.classify_failure(**{**common, "passed": True}, outcome=oc())[0] == "none"
    assert ag.classify_failure(**{**common, "infra_error": "HTTP 500"}, outcome=None)[0] == "infrastructure"
    assert ag.classify_failure(**common, outcome=oc(scope_pass=False))[0] == "coherence"
    assert ag.classify_failure(**common, outcome=oc(functional_pass=True, regression_pass=False))[0] == "coherence"
    assert ag.classify_failure(**common, outcome=oc())[0] == "verification"
    assert ag.classify_failure(**{**common, "agent_status": "timeout"}, outcome=oc())[0] == "execution"
    assert ag.classify_failure(**{**common, "step_repetitions": 3}, outcome=oc())[0] == "execution"


def test_parse_tool_call_validation():
    ok = {"function": {"name": "write_file", "arguments": json.dumps({"path": "a", "content": "b"})}}
    assert ag.parse_tool_call(ok) == ("write_file", {"path": "a", "content": "b"})
    for bad in (
        {"function": {"name": "write_file", "arguments": json.dumps({"path": "a"})}},
        {"function": {"name": "bash", "arguments": json.dumps({"command": 1})}},
        {"function": {"name": "bash", "arguments": json.dumps({"command": "x", "timeout_sec": True})}},
        {"function": {"name": "bash", "arguments": json.dumps({"command": "x", "extra": 1})}},
        {"function": {"name": "bash", "arguments": "[]"}},
    ):
        with pytest.raises(ag.ToolSchemaError):
            ag.parse_tool_call(bad)


def test_agentic_track_writes_json(tmp_path):
    tasks = discover_tasks(make_task(tmp_path / "tasks"))
    agent = ScriptedAgent([{"content": "nothing to do"}])
    cfg = ag.AgenticConfig(trials=2, transport=httpx.MockTransport(agent.handler), probes=fake_probes(),
                           poll_interval_s=0.01)
    ag.run_agentic_track(SPEC, tasks, cfg, server=FakeServer(), results_root=tmp_path / "results", log=lambda *_: None)
    data = read_json(tmp_path / "results" / SPEC.id / "agentic.json")
    assert [d["trial_idx"] for d in data] == [0, 1]
    assert all(d["failure_class"] == "verification" for d in data)
