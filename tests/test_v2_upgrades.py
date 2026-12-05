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
from m5bench.report import CHART_NAMES, generate_all_reports
from m5bench.schema import AgenticTrialResult, ModelSpec, TaskSpec, write_json
from m5bench.tracks import HostProbes
from m5bench.tracks import agentic as ag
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
