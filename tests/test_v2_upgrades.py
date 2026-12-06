"""Tests for M5-Bench v2.0 upgrades: length-truncation recovery, Track Q fidelity, KL divergence, and Pass^k reporting."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from m5bench.hardware import MemSnapshot
from m5bench.parity import check_parity
from m5bench.report import CHART_NAMES, ENVELOPE_CHART_NAME, generate_all_reports
from m5bench.schema import AgenticTrialResult, EnvelopePoint, ModelSpec, TaskSpec, write_json
from m5bench.server import LogEvents, parse_log_events
from m5bench.tracks import HostProbes
from m5bench.tracks import agentic as ag
from m5bench.tracks.envelope import (
    EnvelopeConfig,
    build_independent_prompt,
    run_envelope_suite,
    run_envelope_track,
)
from m5bench.tracks.fidelity import (
    FidelityConfig,
    FidelityTask,
    _exact_norm,
    compute_kl_vs_reference,
    run_fidelity_suite,
)
from m5bench.verifier import VerifierOutcome

SPEC = ModelSpec(id="mock-quant", repo_id="r/mock", model_path="/tmp/none", quant="oQ4e", bits_per_weight=4.5)


def _sse(chunks: list[dict[str, Any]]) -> bytes:
    return b"".join(f"data: {json.dumps(c)}\n\n".encode() for c in chunks) + b"data: [DONE]\n\n"


def _completion_stream(
    content: str = "",
    reasoning: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    finish: str = "stop",
    prompt_tokens: int = 120,
    completion: int = 32,
    reasoning_tokens: int = 8,
) -> bytes:
    chunks: list[dict[str, Any]] = []
    if reasoning:
        chunks.append({"choices": [{"index": 0, "delta": {"reasoning_content": reasoning}}]})
    if content:
        chunks.append({"choices": [{"index": 0, "delta": {"content": content}}]})
    for i, tc in enumerate(tool_calls or []):
        args = tc["arguments"] if isinstance(tc["arguments"], str) else json.dumps(tc["arguments"])
        chunks.append({"choices": [{"index": 0, "delta": {"tool_calls": [
            {"index": i, "id": f"call_{i}", "type": "function", "function": {"name": tc["name"], "arguments": args}}]}}]})
    chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls" if tool_calls else finish}]})
    chunks.append({"choices": [], "usage": {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion,
        "total_tokens": prompt_tokens + completion,
        "prompt_tokens_details": {"cached_tokens": 0},
        "completion_tokens_details": {"reasoning_tokens": reasoning_tokens},
    }})
    return _sse(chunks)


class _FakeServer:
    model_id = SPEC.id
    base_url = "http://mock"

    def get_admin_stats(self) -> dict[str, Any]:
        return {"runtime_cache": {"models": [{"id": self.model_id, "hot_cache_evictions": 0, "hot_cache_hits": 1}]}}

    def get_admin_activity(self) -> dict[str, Any]:
        return {"active_models": {"model_memory_used": 24 * 1024**3, "memory_pressure": {"current_bytes": 25 * 1024**3, "pressure_level": "normal"}}}


def _probes() -> HostProbes:
    return HostProbes(
        mem=lambda: MemSnapshot(
            ts=0.0, wired_gb=26.0, free_gb=30.0, active_gb=20.0, inactive_gb=4.0,
            compressed_gb=0.0, swap_used_mb=0.0, swap_total_mb=1024.0, vm_pressure="normal",
        ),
        panics=lambda: 0,
    )


def _make_dummy_task(tmp_path: Path) -> TaskSpec:
    tdir = tmp_path / "task"
    ws = tdir / "workspace"
    ws.mkdir(parents=True)
    (ws / "hello.txt").write_text("hi\n")
    return TaskSpec(
        task_id="demo_task",
        category="bugfix_reverse",
        difficulty="medium",
        task_dir=tdir,
        instruction="Fix demo.",
        agent_timeout_sec=300,
        max_turns=10,
    )


def test_agentic_length_truncation_recovers_with_nudge(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    task = _make_dummy_task(tmp_path)
    seen_payloads: list[dict[str, Any]] = []
    call_idx = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_payloads.append(json.loads(request.content))
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            body = _completion_stream(content="I was thinking about...", reasoning="still analyzing", finish="length")
        else:
            body = _completion_stream(content="Done.", reasoning="ok", finish="stop")
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(
        ag,
        "verify",
        lambda sb: VerifierOutcome(
            reward=1.0, passed=True, functional_pass=True, reverse_test_pass=True,
            regression_pass=True, scope_pass=True, blockers_passed=True,
            timed_out=False, returncode=0, changed_paths=[], report={"ok": True},
        ),
    )
    cfg = ag.AgenticConfig(
        transport=httpx.MockTransport(handler),
        probes=_probes(),
        timeout_override_sec=900,
        max_turns_override=40,
        max_tokens_per_turn=24_576,
    )

    async def _run() -> AgenticTrialResult:
        async with httpx.AsyncClient(base_url="http://mock", transport=cfg.transport) as client:
            return await ag.run_trial(_FakeServer(), SPEC, task, 0, cfg, client)

    res = asyncio.run(_run())
    assert res.passed is True
    assert res.verifier_report["agent_status"] == "finished"
    assert res.verifier_report["length_truncations"] == 1
    assert res.turns_used == 2
    assert len(seen_payloads) == 2
    assert seen_payloads[0]["max_tokens"] == 24_576
    assert any("per-turn token limit" in str(m.get("content", "")) for m in seen_payloads[1]["messages"])


def test_agentic_three_length_truncations_abort_as_coherence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    task = _make_dummy_task(tmp_path)

    def handler(_request: httpx.Request) -> httpx.Response:
        body = _completion_stream(content="", reasoning="rambling forever", finish="length")
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(
        ag,
        "verify",
        lambda sb: VerifierOutcome(
            reward=0.0, passed=False, functional_pass=False, reverse_test_pass=False,
            regression_pass=False, scope_pass=False, blockers_passed=False,
            timed_out=False, returncode=1, changed_paths=[], report={},
        ),
    )
    cfg = ag.AgenticConfig(transport=httpx.MockTransport(handler), probes=_probes())

    async def _run() -> AgenticTrialResult:
        async with httpx.AsyncClient(base_url="http://mock", transport=cfg.transport) as client:
            return await ag.run_trial(_FakeServer(), SPEC, task, 0, cfg, client)

    res = asyncio.run(_run())
    assert res.passed is False
    assert res.verifier_report["agent_status"] == "length_loop"
    assert res.verifier_report["length_truncations"] == 3
    assert res.failure_class == "coherence"
    assert res.turns_used == 3


def test_compute_kl_vs_reference_math() -> None:
    ref_prompts = [{
        "prompt_id": "p01",
        "mode": "logit_probe",
        "tokens": [{"token": "42", "logprob": -0.05, "top_logprobs": {"42": -0.05, "43": -3.1}}],
    }]
    same = compute_kl_vs_reference(ref_prompts, ref_prompts)
    assert same["kl_vs_ref"] == pytest.approx(0.0, abs=1e-5)
    assert same["top1_agreement"] == pytest.approx(1.0)
    assert same["top5_overlap"] == pytest.approx(1.0)

    cand_prompts = [{
        "prompt_id": "p01",
        "mode": "logit_probe",
        "tokens": [{"token": "43", "logprob": -0.1, "top_logprobs": {"43": -0.1, "42": -2.5}}],
    }]
    diff = compute_kl_vs_reference(ref_prompts, cand_prompts)
    assert diff["kl_vs_ref"] is not None and diff["kl_vs_ref"] > 1.0
    assert diff["top1_agreement"] == pytest.approx(0.0)


def test_run_fidelity_suite_mock() -> None:
    tasks = [
        FidelityTask("c01", "code", "greedy", [{"role": "user", "content": "q"}], "42", _exact_norm("42"), use_reasoning=True),
        FidelityTask("p01", "code", "logit_probe", [{"role": "user", "content": "p"}], "", lambda _s: (True, 1.0), use_reasoning=False),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        req = json.loads(request.content)
        if req.get("logprobs"):
            return httpx.Response(200, json={
                "choices": [{
                    "message": {"content": "int"},
                    "logprobs": {"content": [{"token": "int", "logprob": -0.01, "top_logprobs": [{"token": "int", "logprob": -0.01}, {"token": "str", "logprob": -4.6}]}]},
                }],
                "usage": {"prompt_tokens": 20, "completion_tokens": 1},
            })
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "ANSWER: 42"}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
        })

    cfg = FidelityConfig(transport=httpx.MockTransport(handler), probes=_probes())
    out = asyncio.run(run_fidelity_suite(_FakeServer(), SPEC, cfg, tasks=tasks, log=lambda _m: None))
    assert out["exact_passed"] == 1 and out["exact_total"] == 1
    assert out["exact_match_rate"] == pytest.approx(1.0)
    assert out["has_logprobs"] is True
    assert out["swap_delta_mb"] == 0.0 and out["panics_delta"] == 0


def test_report_v2_multitrial_and_fidelity_plus_parity(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    results_dir = tmp_path / "results"
    models_dir.mkdir()
    for mid, quant, bpw, fid_rate, pass_pattern, top1 in (
        ("qwen4-35b-a3b-oq8e", "oQ8e", 8.5, 0.95, [True, True, True], "42"),
        ("qwen4-35b-a3b-oq4e", "oQ4e", 4.5, 0.85, [True, False, True], "43"),
    ):
        (models_dir / f"{mid}.toml").write_text(
            f'id = "{mid}"\nrepo_id = "mlx-community/{mid}"\nmodel_path = "~/Models/{mid}"\n'
            f'quant = "{quant}"\nbits_per_weight = {bpw}\n'
        )
        trials = []
        for tidx in range(4):
            for k in range(3):
                passed = pass_pattern[k] if tidx == 0 else (tidx < 3)
                trials.append(AgenticTrialResult(
                    model_id=mid, task_id=f"cat/t{tidx}", category="algo_precision", trial_idx=k,
                    reasoning_effort="high", reward=1.0 if passed else 0.0, passed=passed,
                    blockers_passed=passed, functional_pass=passed, reverse_test_pass=passed,
                    regression_pass=True, scope_pass=passed, first_try_pass=passed,
                    failure_class="none" if passed else "verification",
                    failure_detail="" if passed else "failed verifier",
                    wall_s=45.0, turns_used=3, total_prompt_tokens=1000, total_cached_tokens=800,
                    total_completion_tokens=200, total_reasoning_tokens=50,
                    ttft_p50_s=0.5, ttft_p95_s=0.9, decode_tps_median=90.0, decode_tps_p95_low=70.0,
                    schema_error_count=0, step_repetition_count=0,
                    peak_wired_gb=38.0 if "oq8e" in mid else 24.0, swap_delta_mb=0.0, panics_delta=0,
                ))
        write_json(results_dir / mid / "agentic.json", trials)
        write_json(results_dir / mid / "fidelity.json", {
            "model_id": mid,
            "quant": quant,
            "exact_passed": int(fid_rate * 40),
            "exact_total": 40,
            "exact_match_rate": fid_rate,
            "domain_rates": {"code": fid_rate, "math": fid_rate},
            "logit_probe_count": 1,
            "has_logprobs": True,
            "peak_wired_gb": 36.0 if "oq8e" in mid else 22.0,
            "swap_delta_mb": 0.0,
            "panics_delta": 0,
            "prompts": [{
                "prompt_id": "p01",
                "mode": "logit_probe",
                "tokens": [{"token": top1, "logprob": -0.05, "top_logprobs": {top1: -0.05, "42" if top1 == "43" else "43": -3.0}}],
            }],
        })

    parity = check_parity(results_dir)
    assert parity.ok, [str(e) for e in parity.errors]

    cards = {c.model_id: c for c in generate_all_reports(models_dir, results_dir, hardware={"chip": "Apple M5 Pro", "memory_gb": 64})}
    q8, q4 = cards["qwen4-35b-a3b-oq8e"], cards["qwen4-35b-a3b-oq4e"]
    assert q8.trials_per_task == 3
    assert q8.kl_vs_ref == pytest.approx(0.0, abs=1e-5)
    assert q8.top1_agreement_vs_ref == pytest.approx(1.0)
    assert q4.kl_vs_ref is not None and q4.kl_vs_ref > 1.0
    assert q4.top1_agreement_vs_ref == pytest.approx(0.0)
    assert q8.pass_pow_k == pytest.approx(0.75)
    assert q4.pass_pow_k == pytest.approx(0.50)
    assert q4.pass_at_k == pytest.approx(0.75)
    assert 0.0 <= (q4.pass_at_1_ci_low or 0.0) <= q4.pass_at_1 <= (q4.pass_at_1_ci_high or 1.0) <= 1.0

    for name in CHART_NAMES:
        assert (results_dir / "charts" / f"{name}.png").is_file()
    html = (results_dir / "REPORT.html").read_text()
    assert html.count("data:image/png;base64,") == 5
    card_md = (results_dir / "cards" / "qwen4-35b-a3b-oq4e.md").read_text()
    assert "Quantization Fidelity & Logit Calibration (Track Q)" in card_md
    assert "Pass^3" in card_md


def _dummy_trial_res(
    task_id: str,
    trial_idx: int,
    *,
    swap_delta_mb: float = 0.0,
    peak_wired_gb: float = 27.2,
    vm_pressure_after: str = "normal",
    pressure_level_peak: str = "normal",
) -> AgenticTrialResult:
    return AgenticTrialResult(
        model_id=SPEC.id,
        task_id=task_id,
        category="bugfix_reverse",
        trial_idx=trial_idx,
        reasoning_effort="high",
        reward=1.0,
        passed=True,
        blockers_passed=True,
        functional_pass=True,
        reverse_test_pass=True,
        regression_pass=True,
        scope_pass=True,
        first_try_pass=True,
        failure_class="none",
        failure_detail="",
        wall_s=1.0,
        turns_used=1,
        total_prompt_tokens=100,
        total_cached_tokens=50,
        total_completion_tokens=20,
        total_reasoning_tokens=10,
        ttft_p50_s=0.1,
        ttft_p95_s=0.2,
        decode_tps_median=90.0,
        decode_tps_p95_low=80.0,
        schema_error_count=0,
        step_repetition_count=0,
        peak_wired_gb=peak_wired_gb,
        swap_delta_mb=swap_delta_mb,
        panics_delta=0,
        verifier_report={
            "vm_pressure_after": vm_pressure_after,
            "pressure_level_peak": pressure_level_peak,
        },
    )


def test_agentic_benign_background_swap_continues_and_pressure_or_hard_aborts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # (a) 47.0 MB at 27.2 GB wired & normal pressure continues; 12.0 MB at 46.0 GB aborts
    t1 = _make_dummy_task(tmp_path / "t1")
    t1.task_id = "bugfix_reverse/t1"
    t2 = _make_dummy_task(tmp_path / "t2")
    t2.task_id = "bugfix_reverse/t2"
    t3 = _make_dummy_task(tmp_path / "t3")
    t3.task_id = "bugfix_reverse/t3"
    seq = iter([(47.0, 27.2, "normal"), (12.0, 46.0, "normal"), (0.0, 27.0, "normal")])

    async def fake_run_trial(_server, _spec, task, trial_idx, _cfg, _client):
        swap, wired, vmp = next(seq)
        return _dummy_trial_res(task.task_id, trial_idx, swap_delta_mb=swap, peak_wired_gb=wired, vm_pressure_after=vmp)

    monkeypatch.setattr(ag, "run_trial", fake_run_trial)
    logs: list[str] = []
    ckpt = tmp_path / "results" / SPEC.id / "agentic.json"
    cfg = ag.AgenticConfig(trials=1)

    res = asyncio.run(ag.run_agentic_suite(_FakeServer(), SPEC, [t1, t2, t3], cfg, log=logs.append, checkpoint_path=ckpt))
    assert [r.task_id for r in res] == ["bugfix_reverse/t1", "bugfix_reverse/t2"]
    assert any("benign OS background swap tick 47.00 MB" in line and "continuing" in line for line in logs)
    assert any("swap growth 12.00 MB > 8.00 MB under pressure" in line for line in logs)
    assert len(json.loads(ckpt.read_text())) == 2

    # (b) vm_pressure="warn" with 12.0 MB at 27.2 GB wired aborts
    seq_warn = iter([(12.0, 27.2, "warn"), (0.0, 27.0, "normal")])
    monkeypatch.setattr(
        ag,
        "run_trial",
        lambda _s, _sp, task, idx, _c, _cl: asyncio.sleep(
            0, result=_dummy_trial_res(task.task_id, idx, swap_delta_mb=12.0, peak_wired_gb=27.2, vm_pressure_after="warn")
        ),
    )
    res_warn = asyncio.run(ag.run_agentic_suite(_FakeServer(), SPEC, [t1, t2], cfg, log=lambda _m: None))
    assert [r.task_id for r in res_warn] == ["bugfix_reverse/t1"]

    # (c) 600.0 MB unconditionally aborts even at low wired & normal pressure
    monkeypatch.setattr(
        ag,
        "run_trial",
        lambda _s, _sp, task, idx, _c, _cl: asyncio.sleep(
            0, result=_dummy_trial_res(task.task_id, idx, swap_delta_mb=600.0, peak_wired_gb=24.0, vm_pressure_after="normal")
        ),
    )
    logs_hard: list[str] = []
    res_hard = asyncio.run(ag.run_agentic_suite(_FakeServer(), SPEC, [t1, t2], cfg, log=logs_hard.append))
    assert [r.task_id for r in res_hard] == ["bugfix_reverse/t1"]
    assert any("600.00 MB > 512.00 MB — aborting" in line for line in logs_hard)


def test_agentic_checkpoint_and_resume_skips_completed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    t1 = _make_dummy_task(tmp_path / "t1")
    t1.task_id = "bugfix_reverse/t1"
    t2 = _make_dummy_task(tmp_path / "t2")
    t2.task_id = "bugfix_reverse/t2"
    ran: list[tuple[str, int]] = []

    async def fake_run_trial(_server, _spec, task, trial_idx, _cfg, _client):
        ran.append((task.task_id, trial_idx))
        return _dummy_trial_res(task.task_id, trial_idx)

    monkeypatch.setattr(ag, "run_trial", fake_run_trial)
    results_root = tmp_path / "results"
    ckpt = results_root / SPEC.id / "agentic.json"
    write_json(ckpt, [_dummy_trial_res("bugfix_reverse/t1", 0), _dummy_trial_res("bugfix_reverse/t1", 1)])

    cfg = ag.AgenticConfig(trials=2, resume=True)
    res = ag.run_agentic_track(SPEC, [t1, t2], cfg, server=_FakeServer(), results_root=results_root, log=lambda _m: None)
    assert ran == [("bugfix_reverse/t2", 0), ("bugfix_reverse/t2", 1)]
    assert [(r.task_id, r.trial_idx) for r in res] == [
        ("bugfix_reverse/t1", 0),
        ("bugfix_reverse/t1", 1),
        ("bugfix_reverse/t2", 0),
        ("bugfix_reverse/t2", 1),
    ]
    assert len(json.loads(ckpt.read_text())) == 4


def test_parity_and_report_pressure_aware_swap_gate(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    results_dir = tmp_path / "results"
    models_dir.mkdir()
    (models_dir / f"{SPEC.id}.toml").write_text(
        f'id = "{SPEC.id}"\nrepo_id = "mlx-community/{SPEC.id}"\nmodel_path = "~/Models/{SPEC.id}"\n'
        'quant = "oQ4e"\nbits_per_weight = 4.5\n'
    )

    # (a) 47.0 MB at 27.2 GB wired & normal pressure -> parity OK with warning, report healthy=True, raw swap_mb_total=47.0
    write_json(results_dir / SPEC.id / "agentic.json", [
        _dummy_trial_res("bugfix_reverse/t1", 0, swap_delta_mb=47.0, peak_wired_gb=27.2, vm_pressure_after="normal"),
    ])
    rep_benign = check_parity(results_dir, [SPEC.id])
    assert rep_benign.ok
    assert any(i.check == "health.swap" and i.severity == "warning" for i in rep_benign.issues)
    cards_benign = {c.model_id: c for c in generate_all_reports(models_dir, results_dir, hardware={})}
    assert cards_benign[SPEC.id].swap_mb_total == pytest.approx(47.0)
    assert "violates zero-swap" not in cards_benign[SPEC.id].verdict
    assert "PASS" in (results_dir / "cards" / f"{SPEC.id}.md").read_text()

    # (b) 12.0 MB at 46.0 GB wired (or vm_pressure="warn") -> parity error & report unhealthy
    for wired, vmp in ((46.0, "normal"), (27.2, "warn")):
        write_json(results_dir / SPEC.id / "agentic.json", [
            _dummy_trial_res("bugfix_reverse/t1", 0, swap_delta_mb=12.0, peak_wired_gb=wired, vm_pressure_after=vmp),
        ])
        rep_press = check_parity(results_dir, [SPEC.id])
        assert not rep_press.ok
        assert any(i.check == "health.swap" and i.severity == "error" for i in rep_press.issues)
        cards_press = {c.model_id: c for c in generate_all_reports(models_dir, results_dir, hardware={})}
        assert "violates zero-swap" in cards_press[SPEC.id].verdict

    # (c) 600.0 MB at 24.0 GB wired & normal pressure -> unconditionally error & unhealthy
    write_json(results_dir / SPEC.id / "agentic.json", [
        _dummy_trial_res("bugfix_reverse/t1", 0, swap_delta_mb=600.0, peak_wired_gb=24.0, vm_pressure_after="normal"),
    ])
    rep_hard = check_parity(results_dir, [SPEC.id])
    assert not rep_hard.ok
    assert any(i.check == "health.swap" and i.severity == "error" for i in rep_hard.issues)
    cards_hard = {c.model_id: c for c in generate_all_reports(models_dir, results_dir, hardware={})}
    assert "violates zero-swap" in cards_hard[SPEC.id].verdict


def test_parse_log_events_prefill_throttled() -> None:
    ev = parse_log_events("INFO Prefill throttled for request 1\nINFO Prefill throttled again\n")
    assert ev.prefill_throttled_events == 2


def test_envelope_burst_rejection_early_stop_and_staggered_ssd_spill() -> None:
    class EnvServer:
        model_id = SPEC.id
        base_url = "http://mock"

        def __init__(self) -> None:
            self.hot_evict = 0
            self.ssd_loads = 0
            self.ssd_saves = 0
            self.log_text = ""

        def clear_hot_cache(self) -> dict[str, Any]:
            return {}

        def clear_ssd_cache(self) -> dict[str, Any]:
            return {}

        def get_admin_stats(self) -> dict[str, Any]:
            return {
                "runtime_cache": {
                    "models": [
                        {
                            "id": self.model_id,
                            "hot_cache_evictions": self.hot_evict,
                            "hot_cache_hits": 4,
                            "loads": self.ssd_loads,
                            "saves": self.ssd_saves,
                        }
                    ]
                }
            }

        def get_admin_activity(self) -> dict[str, Any]:
            return {
                "active_models": {
                    "model_memory_used": 26 * 1024**3,
                    "memory_pressure": {"current_bytes": 28 * 1024**3, "pressure_level": "normal"},
                }
            }

        def log_offset(self) -> int:
            return len(self.log_text)

        def scan_log_since(self, offset: int) -> LogEvents:
            return parse_log_events(self.log_text[offset:])

    srv = EnvServer()
    state = {"active": 0, "max_active_in_cell": 0, "calls": 0}
    seen_round1_prompts: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        req = json.loads(request.content)
        msgs = req["messages"]
        is_round2 = len(msgs) > 2
        prompt_text = str(msgs[0]["content"]) + str(msgs[1]["content"])
        state["active"] += 1
        state["max_active_in_cell"] = max(state["max_active_in_cell"], state["active"])
        state["calls"] += 1
        try:
            await asyncio.sleep(0.005)
            # Burst N=2 at 64K hits PrefillMemoryExceeded -> early stop before 128K
            if "ACME-" in prompt_text and len(prompt_text) > 150_000:
                return httpx.Response(
                    507,
                    json={"error": "PrefillMemoryExceeded: prompt too large for available memory"},
                )
            if "Independent Session" in prompt_text:
                if not is_round2:
                    seen_round1_prompts.append(msgs[0]["content"][:80])
                    srv.hot_evict += 2
                    srv.ssd_saves += 2
                else:
                    srv.ssd_loads += 2
            cached = 100 if is_round2 else 0
            chunks = [
                {"choices": [{"index": 0, "delta": {"content": "OK."}}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                {
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 120,
                        "completion_tokens": 8,
                        "total_tokens": 128,
                        "prompt_tokens_details": {"cached_tokens": cached},
                    },
                },
            ]
            return httpx.Response(200, content=_sse(chunks), headers={"content-type": "text/event-stream"})
        finally:
            state["active"] -= 1

    cfg = EnvelopeConfig(
        burst_ns=[2],
        contexts=[32_768, 65_536, 131_072],
        staggered_n=8,
        staggered_in_flight=[2],
        transport=httpx.MockTransport(handler),
        probes=_probes(),
        poll_interval_s=0.1,
    )
    pts = asyncio.run(run_envelope_suite(srv, SPEC, cfg, log=lambda _m: None))

    burst_pts = [p for p in pts if p.mode == "burst"]
    # Burst N=2 should pass 32K, reject 64K (>150k chars), and early-stop before 131072
    assert [p.context_tokens for p in burst_pts] == [32_768, 65_536]
    assert burst_pts[0].zone == "hot_ram" and burst_pts[0].all_ok is True
    assert burst_pts[1].zone == "rejected"
    assert burst_pts[1].prefill_rejected_count == 2
    assert burst_pts[1].all_ok is False

    stag_pts = [p for p in pts if p.mode == "staggered"]
    assert len(stag_pts) == 3
    assert all(p.prefix_mode == "independent" and p.n_sessions == 8 and p.max_in_flight == 2 for p in stag_pts)
    assert all(p.zone == "ssd_spill" for p in stag_pts)
    assert all(p.ssd_loads > 0 and p.hot_cache_evictions > 0 for p in stag_pts)
    assert all(p.round2_cached_frac_mean > 0.5 for p in stag_pts)
    # 8 independent prompts per cell have distinct prefixes from token 0
    assert len(set(seen_round1_prompts[:8])) == 8
    # Semaphore strictly capped concurrent requests to <= max_in_flight (2)
    assert state["max_active_in_cell"] <= 2

    # Independent prompt builder has zero shared prefix from char 0
    p0 = build_independent_prompt(0, 4096)
    p1 = build_independent_prompt(1, 4096)
    assert p0[0]["content"][:30] != p1[0]["content"][:30]


def test_envelope_parity_and_6th_chart_report(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    results_dir = tmp_path / "results"
    models_dir.mkdir()
    (models_dir / f"{SPEC.id}.toml").write_text(
        f'id = "{SPEC.id}"\nrepo_id = "mlx-community/{SPEC.id}"\nmodel_path = "~/Models/{SPEC.id}"\n'
        'quant = "oQ4e"\nbits_per_weight = 4.5\n'
    )
    write_json(results_dir / SPEC.id / "agentic.json", [_dummy_trial_res("bugfix_reverse/t1", 0)])
    write_json(
        results_dir / SPEC.id / "fidelity.json",
        {
            "model_id": SPEC.id,
            "quant": "oQ4e",
            "exact_passed": 38,
            "exact_total": 40,
            "exact_match_rate": 0.95,
            "domain_rates": {"code": 1.0},
            "logit_probe_count": 1,
            "has_logprobs": True,
            "peak_wired_gb": 24.0,
            "swap_delta_mb": 0.0,
            "panics_delta": 0,
            "prompts": [{"prompt_id": "p01", "mode": "logit_probe", "tokens": [{"token": "42", "logprob": -0.05, "top_logprobs": {"42": -0.05}}]}],
        },
    )
    env_pts = [
        EnvelopePoint(
            model_id=SPEC.id, mode="burst", prefix_mode="shared", n_sessions=4, max_in_flight=4,
            context_tokens=32_768, label="burst:shared:N4:M4:32K", rounds=2, ok_requests=8, total_requests=8,
            all_ok=True, prefill_rejected_count=0, prefill_throttled_events=0, hot_cache_evictions=0,
            ssd_loads=0, ssd_saves=0, ssd_evictions=0, round1_ttft_p50_s=1.2, round2_ttft_p50_s=0.3,
            round2_ttft_p95_s=0.4, round2_cached_frac_mean=0.95, per_agent_decode_tps_mean=88.0,
            aggregate_decode_tps=260.0, peak_wired_gb=29.5, peak_omlx_footprint_gb=28.0,
            pressure_level_peak="normal", swap_delta_mb=0.0, panics_delta=0, zone="hot_ram", stopped_reason="",
        ),
        EnvelopePoint(
            model_id=SPEC.id, mode="staggered", prefix_mode="independent", n_sessions=8, max_in_flight=1,
            context_tokens=131_072, label="staggered:indep:N8:M1:128K", rounds=2, ok_requests=16, total_requests=16,
            all_ok=True, prefill_rejected_count=0, prefill_throttled_events=0, hot_cache_evictions=12,
            ssd_loads=8, ssd_saves=8, ssd_evictions=0, round1_ttft_p50_s=18.0, round2_ttft_p50_s=2.4,
            round2_ttft_p95_s=3.1, round2_cached_frac_mean=0.92, per_agent_decode_tps_mean=76.0,
            aggregate_decode_tps=76.0, peak_wired_gb=33.0, peak_omlx_footprint_gb=31.0,
            pressure_level_peak="normal", swap_delta_mb=0.0, panics_delta=0, zone="ssd_spill", stopped_reason="",
        ),
        EnvelopePoint(
            model_id=SPEC.id, mode="burst", prefix_mode="shared", n_sessions=8, max_in_flight=8,
            context_tokens=65_536, label="burst:shared:N8:M8:64K", rounds=2, ok_requests=8, total_requests=16,
            all_ok=False, prefill_rejected_count=4, prefill_throttled_events=1, hot_cache_evictions=4,
            ssd_loads=0, ssd_saves=0, ssd_evictions=0, round1_ttft_p50_s=4.5, round2_ttft_p50_s=0.0,
            round2_ttft_p95_s=0.0, round2_cached_frac_mean=0.0, per_agent_decode_tps_mean=0.0,
            aggregate_decode_tps=0.0, peak_wired_gb=36.0, peak_omlx_footprint_gb=34.0,
            pressure_level_peak="soft", swap_delta_mb=0.0, panics_delta=0, zone="rejected", stopped_reason="prefill_rejected=4",
        ),
    ]
    write_json(results_dir / SPEC.id / "envelope.json", env_pts)

    rep = check_parity(results_dir, [SPEC.id])
    assert rep.ok
    assert any(i.check == "envelope.boundary" and i.severity == "warning" for i in rep.issues)

    cards = generate_all_reports(models_dir, results_dir, hardware={"chip": "Apple M5 Pro", "memory_gb": 64})
    assert len(cards) == 1
    for name in list(CHART_NAMES) + [ENVELOPE_CHART_NAME]:
        assert (results_dir / "charts" / f"{name}.png").is_file()
        assert (results_dir / "charts" / f"{name}.svg").is_file()
    html = (results_dir / "REPORT.html").read_text()
    assert html.count("data:image/png;base64,") == 6
    lb = (results_dir / "LEADERBOARD.md").read_text()
    assert f"{ENVELOPE_CHART_NAME}.png" in lb
    card_md = (results_dir / "cards" / f"{SPEC.id}.md").read_text()
    assert "Joint Subagent × Context Envelope (Track D)" in card_md
    assert "staggered" in card_md and "ssd_spill" in card_md


def test_envelope_cli_and_throttled_zone(tmp_path: Path) -> None:
    from m5bench.cli import build_parser

    ns = build_parser().parse_args(["envelope", "--model", "qwen4-35b-a3b-oq4e", "--contexts", "32k,64k"])
    assert ns.cmd == "envelope" and ns.contexts == "32k,64k"

    class ThrottledServer:
        model_id = SPEC.id
        base_url = "http://mock"

        def __init__(self) -> None:
            self.logs = ""

        def clear_hot_cache(self) -> dict[str, Any]:
            return {}

        def clear_ssd_cache(self) -> dict[str, Any]:
            return {}

        def get_admin_stats(self) -> dict[str, Any]:
            return {"runtime_cache": {"models": [{"id": self.model_id}]}}

        def get_admin_activity(self) -> dict[str, Any]:
            return {"active_models": {"memory_pressure": {"current_bytes": 24 * 1024**3, "pressure_level": "normal"}}}

        def log_offset(self) -> int:
            return len(self.logs)

        def scan_log_since(self, offset: int) -> LogEvents:
            return parse_log_events(self.logs[offset:])

    srv = ThrottledServer()

    def handler(_request: httpx.Request) -> httpx.Response:
        srv.logs += "INFO Prefill throttled\n"
        body = _completion_stream(content="OK", reasoning="", finish="stop", reasoning_tokens=0)
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    cfg = EnvelopeConfig(
        burst_ns=[2],
        contexts=[32_768],
        staggered_n=0,
        transport=httpx.MockTransport(handler),
        probes=_probes(),
        poll_interval_s=0.1,
    )
    pts = run_envelope_track(SPEC, cfg, server=srv, results_root=tmp_path / "results", log=lambda _m: None)
    assert len(pts) == 1
    assert pts[0].zone == "throttled"
    assert pts[0].prefill_throttled_events >= 1
    assert (tmp_path / "results" / SPEC.id / "envelope.json").is_file()


def test_detect_wired_limits_and_context_auto_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    from m5bench import hardware as hw
    from m5bench.cli import build_parser
    from m5bench.tracks import context as cx

    assert 358_400 in cx.DEFAULT_DEPTHS and 409_600 in cx.DEFAULT_DEPTHS
    assert cx.ContextConfig().hard_stop_wired_gb is None
    assert EnvelopeConfig().hard_stop_wired_gb is None

    ns_ctx = build_parser().parse_args(["context", "--model", "qwen4-35b-a3b-oq4e", "--hard-stop-wired-gb", "49.0"])
    assert ns_ctx.hard_stop_wired_gb == 49.0
    ns_env = build_parser().parse_args(["envelope", "--model", "qwen4-35b-a3b-oq4e", "--hard-stop-wired-gb", "49.0"])
    assert ns_env.hard_stop_wired_gb == 49.0

    monkeypatch.setattr(hw, "sysctl", lambda name: "51200" if name == "iogpu.wired_limit_mb" else "0")
    assert hw.detect_wired_limits() == (50.0, 47.5)

    monkeypatch.setattr(hw, "sysctl", lambda name: "53248" if name == "iogpu.wired_limit_mb" else "0")
    assert hw.detect_wired_limits() == (52.0, 49.0)
    monkeypatch.setattr(hw, "run_cmd", lambda _args: "")
    snap_hw = hw.probe_hardware()
    assert snap_hw["iogpu_wired_limit_mb"] == 53248
    assert snap_hw["metal_wired_cap_gb"] == 52.0

    monkeypatch.setattr(hw, "sysctl", lambda _name: "0")
    assert hw.detect_wired_limits() == (50.0, 47.5)

    # ContextConfig(hard_stop_wired_gb=None) at 52 GiB (49.0 GB) allows 48.1 GB and stops on projected >= 49.0.
    monkeypatch.setattr(cx, "detect_wired_limits", lambda: (52.0, 49.0))
    state = {"wired": 44.0}

    def fake_mem() -> MemSnapshot:
        return MemSnapshot(
            ts=0.0, wired_gb=state["wired"], free_gb=12.0, active_gb=10.0, inactive_gb=2.0,
            compressed_gb=0.0, swap_used_mb=0.0, swap_total_mb=1024.0, vm_pressure="normal",
        )

    class CtxSrv:
        model_id = SPEC.id
        base_url = "http://mock"

        def clear_hot_cache(self) -> dict[str, Any]:
            return {}

        def clear_ssd_cache(self) -> dict[str, Any]:
            return {}

        def get_admin_stats(self) -> dict[str, Any]:
            return {}

        def get_admin_activity(self) -> dict[str, Any]:
            return {"active_models": {"memory_pressure": {"current_bytes": 40 * 1024**3, "pressure_level": "normal"}}}

        def log_offset(self) -> int:
            return 0

        def scan_log_since(self, _off: int) -> LogEvents:
            return LogEvents()

    import re

    def ctx_handler(request: httpx.Request) -> httpx.Response:
        msgs = json.loads(request.content)["messages"]
        if len(msgs) == 2:
            is_4k = len(msgs[1]["content"]) >= 12000
            state["wired"] = 48.1 if is_4k else 46.0
            codes = re.findall(r"code for the (\S+) service is ([A-Z]+-\d{4})", msgs[1]["content"])
            ans = "\n".join(f"{s}: {c}" for s, c in codes)
            return httpx.Response(200, content=_sse([
                {"choices": [{"index": 0, "delta": {"content": ans}}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                {"choices": [], "usage": {"prompt_tokens": 4000 if is_4k else 2000, "completion_tokens": 20, "prompt_tokens_details": {"cached_tokens": 0}}},
            ]), headers={"content-type": "text/event-stream"})
        return httpx.Response(200, content=_completion_stream(content="CODE", reasoning="", finish="stop", reasoning_tokens=0),
                              headers={"content-type": "text/event-stream"})

    cfg = cx.ContextConfig(
        depths=[2000, 4000, 8000],
        hard_stop_wired_gb=None,
        poll_interval_s=0.01,
        transport=httpx.MockTransport(ctx_handler),
        probes=HostProbes(mem=fake_mem, panics=lambda: 0),
    )
    pts = asyncio.run(cx.run_context_sweep(CtxSrv(), SPEC, cfg, log=lambda _m: None))
    assert [p.ok for p in pts] == [True, True, False]
    assert pts[1].peak_wired_gb == pytest.approx(48.1, abs=0.05)
    assert pts[2].stopped_reason.startswith("projected_wired_gb")


def test_report_adapts_wired_thresholds_for_52_gib(tmp_path: Path) -> None:
    from m5bench.report import _effective_wired_limits, build_bundle
    from m5bench.schema import ContextPoint

    assert _effective_wired_limits(None) == (50.0, 47.5)
    assert _effective_wired_limits({"iogpu_wired_limit_mb": 51200}) == (50.0, 47.5)
    assert _effective_wired_limits({"iogpu_wired_limit_mb": 53248}) == (52.0, 49.0)

    ctx_pts = [
        ContextPoint(
            model_id=SPEC.id, target_tokens=65_536, label="64K", actual_prompt_tokens=65_500,
            ok=True, stopped_reason="", recall_hits=3, recall_total=3, matched_tokens=["A", "B", "C"],
            cold_ttft_s=2.0, cold_prefill_tps=5000.0, warm_ttft_s=0.2, warm_cached_tokens=65_000,
            warm_cached_frac=0.99, warm_decode_tps=85.0, decode_retention_vs_64k=1.0,
            peak_wired_gb=48.1, free_gb_min=10.0, swap_delta_mb=0.0, pressure_level="normal", panics_delta=0,
        )
    ]
    trial = _dummy_trial_res("bugfix_reverse/t1", 0, peak_wired_gb=48.1)

    b_50 = build_bundle(SPEC, {}, [], ctx_pts, [trial], {"iogpu_wired_limit_mb": 51200})
    assert b_50.healthy is False
    assert b_50.card.max_healthy_ctx_tokens == 0
    assert "exceeds 47.5 GB" in b_50.card.verdict

    b_52 = build_bundle(SPEC, {}, [], ctx_pts, [trial], {"iogpu_wired_limit_mb": 53248})
    assert b_52.healthy is True
    assert b_52.card.max_healthy_ctx_tokens == 65_536
    assert "exceeds" not in b_52.card.verdict

    # Also verify full report generation + chart labels with 52 GiB hardware metadata
    models_dir = tmp_path / "models"
    results_dir = tmp_path / "results"
    models_dir.mkdir()
    (models_dir / f"{SPEC.id}.toml").write_text(
        f'id = "{SPEC.id}"\nrepo_id = "r/m"\nmodel_path = "~/Models/{SPEC.id}"\nquant = "oQ4e"\nbits_per_weight = 4.5\n'
    )
    write_json(results_dir / SPEC.id / "context.json", ctx_pts)
    write_json(results_dir / SPEC.id / "agentic.json", [trial])
    cards = generate_all_reports(models_dir, results_dir, hardware={"iogpu_wired_limit_mb": 53248, "metal_wired_cap_gb": 52.0})
    assert len(cards) == 1
    card_md = (results_dir / "cards" / f"{SPEC.id}.md").read_text()
    assert "49.0 GB" in card_md
    assert "FAIL" not in card_md.split("## Memory, Swap & Panic Health")[1].split("## Composite")[0]


def test_track_d_boundary_swap_is_warning_and_sweep2_continues(tmp_path: Path) -> None:
    from m5bench.report import build_bundle

    # 1. Parity + Report: deliberate Track D boundary swap stop (866 MB) is a parity warning and keeps healthy=True
    #    when healthy Track D cells also exist.
    models_dir = tmp_path / "models"
    results_dir = tmp_path / "results"
    models_dir.mkdir()
    (models_dir / f"{SPEC.id}.toml").write_text(
        f'id = "{SPEC.id}"\nrepo_id = "r/m"\nmodel_path = "~/Models/{SPEC.id}"\nquant = "oQ4e"\nbits_per_weight = 4.5\n'
    )
    healthy_pt = EnvelopePoint(
        model_id=SPEC.id, mode="burst", prefix_mode="shared", n_sessions=2, max_in_flight=2,
        context_tokens=32_768, label="burst:shared:N2:M2:32K", rounds=2, ok_requests=4, total_requests=4,
        all_ok=True, prefill_rejected_count=0, prefill_throttled_events=0, hot_cache_evictions=0,
        ssd_loads=0, ssd_saves=0, ssd_evictions=0, round1_ttft_p50_s=1.0, round2_ttft_p50_s=0.2,
        round2_ttft_p95_s=0.3, round2_cached_frac_mean=0.95, per_agent_decode_tps_mean=90.0,
        aggregate_decode_tps=170.0, peak_wired_gb=29.0, peak_omlx_footprint_gb=28.0,
        pressure_level_peak="normal", swap_delta_mb=0.0, panics_delta=0, zone="hot_ram", stopped_reason="",
    )
    boundary_swap_pt = EnvelopePoint(
        model_id=SPEC.id, mode="staggered", prefix_mode="independent", n_sessions=8, max_in_flight=2,
        context_tokens=131_072, label="staggered:indep:N8:M2:128K", rounds=2, ok_requests=16, total_requests=16,
        all_ok=True, prefill_rejected_count=0, prefill_throttled_events=0, hot_cache_evictions=12,
        ssd_loads=8, ssd_saves=8, ssd_evictions=0, round1_ttft_p50_s=20.0, round2_ttft_p50_s=3.5,
        round2_ttft_p95_s=4.5, round2_cached_frac_mean=0.90, per_agent_decode_tps_mean=75.0,
        aggregate_decode_tps=120.0, peak_wired_gb=48.2, peak_omlx_footprint_gb=46.0,
        pressure_level_peak="soft", swap_delta_mb=866.12, panics_delta=0, zone="unsafe",
        stopped_reason="pressured_swap_mb=866.12",
    )
    write_json(results_dir / SPEC.id / "agentic.json", [_dummy_trial_res("bugfix_reverse/t1", 0)])
    write_json(results_dir / SPEC.id / "envelope.json", [healthy_pt, boundary_swap_pt])

    rep = check_parity(results_dir, [SPEC.id])
    assert rep.ok, [str(e) for e in rep.errors]
    assert any(i.check == "health.swap" and i.severity == "warning" for i in rep.issues)

    cards = generate_all_reports(models_dir, results_dir, hardware={})
    assert cards[0].swap_mb_total == pytest.approx(0.0)
    assert cards[0].peak_wired_gb == pytest.approx(29.0)
    lb = (results_dir / "LEADERBOARD.md").read_text()
    assert "| OK |" in lb

    # If *all* Track D cells are unhealthy/stopped, ModelBundle.healthy must be False.
    b_all_bad = build_bundle(SPEC, {}, [], [], [_dummy_trial_res("bugfix_reverse/t1", 0)], {}, envelope=[boundary_swap_pt])
    assert b_all_bad.healthy is False

    # Any panic in Track D must still error in parity & fail health.
    panic_pt = EnvelopePoint(**{**boundary_swap_pt.__dict__, "panics_delta": 1, "stopped_reason": "kernel_panic"})
    write_json(results_dir / SPEC.id / "envelope.json", [healthy_pt, panic_pt])
    rep_panic = check_parity(results_dir, [SPEC.id])
    assert not rep_panic.ok
    assert any(i.check == "health.panic" and i.severity == "error" for i in rep_panic.issues)

    # 2. Sweep 1 swap boundary stop breaks only that inner N loop and still runs Sweep 2 (staggered).
    class SwapSrv:
        model_id = SPEC.id
        base_url = "http://mock"

        def clear_hot_cache(self) -> dict[str, Any]:
            return {}

        def clear_ssd_cache(self) -> dict[str, Any]:
            return {}

        def get_admin_stats(self) -> dict[str, Any]:
            return {"runtime_cache": {"models": [{"id": self.model_id}]}}

        def get_admin_activity(self) -> dict[str, Any]:
            return {"active_models": {"memory_pressure": {"current_bytes": 26 * 1024**3, "pressure_level": "normal"}}}

        def log_offset(self) -> int:
            return 0

        def scan_log_since(self, _off: int) -> LogEvents:
            return LogEvents()

    swap_state = {"burst_hit_64k": False, "reads": 0}

    def swap_mem() -> MemSnapshot:
        swap_state["reads"] += 1
        # Spike swap to 680 MB during the 64K burst cell, then stay stable (0 delta) in Sweep 2.
        used = 700.0 if swap_state["burst_hit_64k"] else 20.0
        return MemSnapshot(
            ts=0.0, wired_gb=30.0, free_gb=20.0, active_gb=20.0, inactive_gb=4.0,
            compressed_gb=0.0, swap_used_mb=used, swap_total_mb=1024.0, vm_pressure="normal",
        )

    def swap_handler(request: httpx.Request) -> httpx.Response:
        msgs = json.loads(request.content)["messages"]
        txt = str(msgs[0]["content"]) + str(msgs[1]["content"])
        if "ACME-" in txt and len(txt) > 150_000:
            swap_state["burst_hit_64k"] = True
        else:
            swap_state["burst_hit_64k"] = False
        body = _completion_stream(content="OK", reasoning="", finish="stop", reasoning_tokens=0)
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    cfg = EnvelopeConfig(
        burst_ns=[2],
        contexts=[32_768, 65_536, 131_072],
        staggered_n=2,
        staggered_in_flight=[1],
        transport=httpx.MockTransport(swap_handler),
        probes=HostProbes(mem=swap_mem, panics=lambda: 0),
        poll_interval_s=0.05,
    )
    pts = asyncio.run(run_envelope_suite(SwapSrv(), SPEC, cfg, log=lambda _m: None))
    burst_ctxs = [p.context_tokens for p in pts if p.mode == "burst"]
    stag_ctxs = [p.context_tokens for p in pts if p.mode == "staggered"]
    # Burst N=2 stopped after 64K swap spike (before 131072), yet Sweep 2 staggered still ran!
    assert burst_ctxs == [32_768, 65_536]
    assert len(stag_ctxs) >= 1



