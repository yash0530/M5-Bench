"""Tests for m5bench.report using realistic synthetic Track A/B/C fixtures."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from m5bench import report
from m5bench.report import generate_all_reports
from m5bench.schema import (
    AgenticTrialResult,
    ConcurrencyPoint,
    ContextPoint,
    ModelCard,
    TurnTelemetry,
    write_json,
)

REPO_MODELS = Path(__file__).resolve().parents[1] / "models"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
CHARTS = (
    "pareto_quality_vs_memory",
    "concurrency_cache_purge",
    "context_health_envelope",
    "agentic_failure_taxonomy",
)
CATEGORIES = ("debugging", "feature", "refactor", "systems", "data")
HARDWARE = {
    "chip": "Apple M5 Pro",
    "memory_gb": 64,
    "gpu_cores": 20,
    "macos": "26.2",
    "omlx_version": "0.9.0",
}

# Per-quant "personality" so the two synthetic models are distinguishable.
PROFILES = {
    "qwen4-35b-a3b-oq5e": {"weights": 26.1, "decode": 92.0, "prefill": 2150.0, "pass_mod": 3, "evict_from": 6},
    "qwen4-35b-a3b-oq6e": {"weights": 30.8, "decode": 81.0, "prefill": 1980.0, "pass_mod": 4, "evict_from": 5},
}


# ----------------------------------------------------------------------------------------
# Fixture builders
# ----------------------------------------------------------------------------------------


def _conc_points(mid: str, prof: dict) -> list[ConcurrencyPoint]:
    pts = []
    for hot, extra in (("2GB", 0), ("8GB", 2)):
        for n in (1, 2, 4, 6, 8):
            evict = max(0, (n - prof["evict_from"] - extra + 1)) * 37
            pts.append(
                ConcurrencyPoint(
                    model_id=mid, n_concurrent=n, prompt_prefix_tokens=24_000, hot_cache_max_size=hot,
                    all_ok=True, ok_count=n, hot_cache_evictions=evict, hot_cache_hits=40 * n,
                    hot_cache_promotions=3 * n, hot_cache_size_bytes=int(1.6e9), hot_cache_max_bytes=int(2e9),
                    ssd_evictions=0, ssd_loads=evict // 2, ssd_saves=10 * n, ssd_write_drops=0,
                    ssd_inline_write_fallbacks=0, gdn_checkpoint_loads=n, gdn_checkpoint_walkbacks=0,
                    pressure_level_peak="normal" if n < 8 else "warn", pressure_shrink_events=0,
                    mtp_parked=n >= 4, turn1_ttft_p50_s=4.1 + 0.6 * n, turn1_ttft_p95_s=5.0 + 0.9 * n,
                    turn2_ttft_p50_s=0.35 + 0.08 * n + 0.01 * evict, turn2_ttft_p95_s=0.6 + 0.15 * n + 0.02 * evict,
                    turn2_ttft_p99_s=0.8 + 0.2 * n + 0.03 * evict, turn2_cached_frac_mean=0.97 - 0.002 * evict,
                    per_agent_decode_tps_mean=prof["decode"] / (1 + 0.18 * (n - 1)),
                    aggregate_decode_tps=prof["decode"] * n / (1 + 0.18 * (n - 1)),
                    peak_wired_gb=prof["weights"] + 1.2 * n + (6 if hot == "8GB" else 0),
                    peak_omlx_footprint_gb=prof["weights"] + 1.5 * n, swap_delta_mb=0.0, panics_delta=0,
                )
            )
    return pts


def _ctx_points(mid: str, prof: dict) -> list[ContextPoint]:
    pts = []
    for i, tokens in enumerate((8192, 32768, 65536, 131072, 196608, 262144)):
        wired = prof["weights"] + 0.06 * tokens / 1024
        pts.append(
            ContextPoint(
                model_id=mid, target_tokens=tokens, label=f"{tokens // 1024}K", actual_prompt_tokens=tokens - 211,
                ok=True, stopped_reason="stop", recall_hits=5 if tokens < 200_000 else 4, recall_total=5,
                matched_tokens=["alpha", "bravo"], cold_ttft_s=tokens / prof["prefill"] * (1 + 0.1 * i),
                cold_prefill_tps=prof["prefill"] / (1 + 0.1 * i),
                warm_ttft_s=None if i == 0 else 0.4 + 0.002 * tokens / 1024,
                warm_cached_tokens=tokens - 300, warm_cached_frac=0.99,
                warm_decode_tps=None if i == 0 else prof["decode"] * (1 - 0.0006 * tokens / 1024),
                decode_retention_vs_64k=None if i == 0 else round(1.0 - 0.0009 * (tokens - 65536) / 1024, 3),
                peak_wired_gb=wired, free_gb_min=64 - wired - 6, swap_delta_mb=0.0,
                pressure_level="normal" if wired < 45 else "warn", panics_delta=0,
            )
        )
    return pts


def _trials(mid: str, prof: dict) -> list[AgenticTrialResult]:
    trials = []
    classes = ("execution", "coherence", "verification", "infrastructure")
    for k in range(20):
        cat = CATEGORIES[k % 5]
        passed = k % prof["pass_mod"] != 0
        fc = "none" if passed else classes[k % 4]
        turns = [
            TurnTelemetry(turn_idx=j, prompt_tokens=6000 + 900 * j, cached_tokens=5600 + 880 * j if j else 0,
                          completion_tokens=420, reasoning_tokens=None if j % 2 else 300, ttft_s=0.4 + 0.05 * j,
                          wall_s=5.5, prefill_tps=1900.0, decode_tps=prof["decode"] - j, finish_reason="tool_calls",
                          tool_calls_count=1, schema_errors=1 if (k == 3 and j == 0) else 0)
            for j in range(6)
        ]
        trials.append(
            AgenticTrialResult(
                model_id=mid, task_id=f"{cat}-{k:02d}", category=cat, trial_idx=0, reasoning_effort="xhigh",
                reward=1.0 if passed else 0.0, passed=passed, blockers_passed=passed or k % 2 == 0,
                functional_pass=passed, reverse_test_pass=(passed if k % 3 == 0 else None),
                regression_pass=True, scope_pass=passed or fc != "verification", first_try_pass=passed and k % 4 != 1,
                failure_class=fc, failure_detail="" if passed else f"synthetic {fc} failure",
                wall_s=120.0 + 11 * k, turns_used=len(turns), total_prompt_tokens=sum(t.prompt_tokens for t in turns),
                total_cached_tokens=sum(t.cached_tokens for t in turns),
                total_completion_tokens=sum(t.completion_tokens for t in turns) + 50 * k, total_reasoning_tokens=900,
                ttft_p50_s=0.52 + 0.01 * k, ttft_p95_s=0.9 + 0.02 * k, decode_tps_median=prof["decode"] - 2,
                decode_tps_p95_low=prof["decode"] * 0.7, schema_error_count=sum(t.schema_errors for t in turns),
                step_repetition_count=0, peak_wired_gb=prof["weights"] + 4.5, swap_delta_mb=0.0, panics_delta=0,
                turns=turns, verifier_report={"tests": {"passed": int(passed)}},
            )
        )
    return trials


def _setup(tmp_path: Path, tracks: dict[str, str] | None = None, hardware_file: bool = True) -> tuple[Path, Path]:
    """Create models/ and results/ under tmp_path. ``tracks`` maps model_id -> subset of 'ABC'."""
    tracks = tracks or {mid: "ABC" for mid in PROFILES}
    models_dir = tmp_path / "models"
    results_dir = tmp_path / "results"
    models_dir.mkdir()
    shutil.copy(REPO_MODELS / "TEMPLATE.toml", models_dir / "TEMPLATE.toml")
    for mid, which in tracks.items():
        shutil.copy(REPO_MODELS / f"{mid}.toml", models_dir / f"{mid}.toml")
        prof = PROFILES[mid]
        mdir = results_dir / mid
        if "A" in which:
            write_json(mdir / "concurrency.json", _conc_points(mid, prof))
        if "B" in which:
            write_json(mdir / "context.json", _ctx_points(mid, prof))
        if "C" in which:
            write_json(mdir / "agentic.json", _trials(mid, prof))
    if hardware_file:
        write_json(results_dir / "hardware" / "2026-12-01T10-00-00.json", {"chip": "Apple M5 Pro", "memory_gb": 64})
    return models_dir, results_dir


def _assert_png(path: Path) -> None:
    assert path.is_file(), path
    data = path.read_bytes()
    assert len(data) > 1024, f"{path} too small ({len(data)} bytes)"
    assert data[:8] == PNG_MAGIC, f"{path} is not a PNG"


def _assert_outputs(results_dir: Path, model_ids) -> None:
    for mid in model_ids:
        card = results_dir / "cards" / f"{mid}.md"
        assert card.is_file() and card.stat().st_size > 1024
    lb = results_dir / "LEADERBOARD.md"
    rep = results_dir / "REPORT.html"
    assert lb.is_file() and lb.stat().st_size > 0
    assert rep.is_file() and rep.stat().st_size > 1024
    for name in CHARTS:
        _assert_png(results_dir / "charts" / f"{name}.png")
        svg = results_dir / "charts" / f"{name}.svg"
        assert svg.is_file() and svg.read_text().lstrip().startswith(("<?xml", "<svg"))


# ----------------------------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------------------------


def test_full_two_model_report(tmp_path: Path) -> None:
    models_dir, results_dir = _setup(tmp_path)
    cards = generate_all_reports(models_dir, results_dir, hardware=HARDWARE)

    assert [type(c) for c in cards] == [ModelCard, ModelCard]
    assert {c.model_id for c in cards} == set(PROFILES)
    _assert_outputs(results_dir, PROFILES)

    by_id = {c.model_id: c for c in cards}
    q5, q6 = by_id["qwen4-35b-a3b-oq5e"], by_id["qwen4-35b-a3b-oq6e"]
    # oq5e passes k % 3 != 0 -> 13/20 ; oq6e passes k % 4 != 0 -> 15/20
    assert q5.tasks_total == q6.tasks_total == 20
    assert q5.tasks_passed == 13 and q5.pass_at_1 == pytest.approx(0.65)
    assert q6.tasks_passed == 15 and q6.pass_at_1 == pytest.approx(0.75)
    assert cards[0].model_id == "qwen4-35b-a3b-oq6e"  # leaderboard order: Pass@1 desc

    for c in cards:
        assert c.hardware == HARDWARE
        assert sum(c.failure_taxonomy.values()) == 20
        assert c.failure_taxonomy["none"] == c.tasks_passed
        assert set(c.failure_taxonomy) >= {"execution", "coherence", "verification", "infrastructure"}
        assert 0 < c.blocker_pass_rate <= 1
        assert c.reverse_test_pass_rate is not None and 0 <= c.reverse_test_pass_rate <= 1
        assert 0 < c.first_try_pass_rate <= c.pass_at_1
        assert 0 < c.schema_violation_rate < 0.05
        assert c.median_tokens_to_solution > 0
        assert c.solved_tasks_per_hour > 0
        assert c.quality_per_gb == pytest.approx(c.pass_at_1 * 100 / c.peak_wired_gb, rel=1e-3)
        assert c.swap_mb_total == 0 and c.panics_total == 0
        assert c.cold_ttft_64k_s is not None and c.prefill_64k_tps is not None
        assert 0 < c.kv_prefix_cache_hit_pct < 100
        assert c.max_healthy_ctx_tokens > 0 and c.healthy_ctx_label
        assert c.verdict

    # resident weights parsed from the toml notes ("~30.8 GB resident weights")
    assert q6.resident_weights_gb == pytest.approx(30.8)
    # Track A envelope: 2GB evictions start at N=evict_from; 8GB shifts by +2
    assert q5.max_subagents_no_purge == 4 and q5.max_subagents_no_purge_8gb == 6
    assert q6.max_subagents_no_purge == 4 and q6.max_subagents_no_purge_8gb == 6

    card_md = (results_dir / "cards" / "qwen4-35b-a3b-oq6e.md").read_text()
    for section in ("Provenance", "Concurrency & Cache-Purge Envelope", "Context Health Envelope",
                    "Quality & FrontierCode Reliability", "Latency & Throughput Tails",
                    "Memory, Swap & Panic Health", "Composite Efficiency", "Verdict"):
        assert f"## {section}" in card_md
    assert "Apple M5 Pro" in card_md

    lb = (results_dir / "LEADERBOARD.md").read_text()
    assert "Recommended Config on M5 Pro 64 GB" in lb
    assert "**Recommended: `qwen4-35b-a3b-oq6e`**" in lb
    assert lb.index("qwen4-35b-a3b-oq6e") < lb.index("qwen4-35b-a3b-oq5e")
    # 8GB hot cache buys 6 purge-free subagents while staying under 47.5 GB wired
    assert 'hot_cache_max_size = "8GB"' in lb and "up to **6**" in lb

    html = (results_dir / "REPORT.html").read_text()
    assert html.startswith("<!doctype html>")
    assert html.count("data:image/png;base64,") == 4
    assert "prefers-color-scheme: dark" in html

    saved = json.loads((results_dir / "cards" / "qwen4-35b-a3b-oq6e.json").read_text())
    assert saved["pass_at_1"] == pytest.approx(0.75)


def test_partial_tracks_without_agentic(tmp_path: Path) -> None:
    models_dir, results_dir = _setup(tmp_path, {"qwen4-35b-a3b-oq5e": "AB", "qwen4-35b-a3b-oq6e": "A"})
    cards = generate_all_reports(models_dir, results_dir)
    _assert_outputs(results_dir, PROFILES)

    by_id = {c.model_id: c for c in cards}
    q5, q6 = by_id["qwen4-35b-a3b-oq5e"], by_id["qwen4-35b-a3b-oq6e"]
    for c in cards:
        assert c.tasks_total == 0 and c.pass_at_1 == 0.0
        assert c.reverse_test_pass_rate is None
        assert c.median_tokens_to_solution == 0.0 and c.solved_tasks_per_hour == 0.0
        assert c.schema_violation_rate == 0.0
        assert c.warm_ttft_p50_s > 0 and c.decode_tps_median > 0  # Track A fallbacks
        assert c.verdict.startswith("PARTIAL")
        assert c.hardware == {"chip": "Apple M5 Pro", "memory_gb": 64}  # latest snapshot discovered
    # Track-A-only model has no context envelope
    assert q6.max_healthy_ctx_tokens == 0 and q6.cold_ttft_64k_s is None and q6.decode_retention_max_ctx_pct is None
    assert q5.max_healthy_ctx_tokens > 0 and q5.prefill_64k_tps is not None

    card = (results_dir / "cards" / "qwen4-35b-a3b-oq6e.md").read_text()
    assert "_No data recorded for this section yet._" in card
    assert "Provisional" in (results_dir / "LEADERBOARD.md").read_text()


def test_mixed_partial_and_full_ranks_full_first(tmp_path: Path) -> None:
    models_dir, results_dir = _setup(tmp_path, {"qwen4-35b-a3b-oq5e": "ABC", "qwen4-35b-a3b-oq6e": "B"})
    cards = generate_all_reports(models_dir, results_dir, hardware=HARDWARE)
    assert [c.model_id for c in cards] == ["qwen4-35b-a3b-oq5e", "qwen4-35b-a3b-oq6e"]
    _assert_outputs(results_dir, PROFILES)
    q6 = cards[1]
    assert q6.max_subagents_no_purge == 0 and q6.max_subagents_no_purge_8gb is None


def test_reverse_none_zero_swap_and_unhealthy(tmp_path: Path) -> None:
    models_dir, results_dir = _setup(tmp_path)
    # oq5e: every reverse_test_pass is None; zero turn telemetry; zero wall time
    p5 = results_dir / "qwen4-35b-a3b-oq5e" / "agentic.json"
    trials = json.loads(p5.read_text())
    for t in trials:
        t["reverse_test_pass"] = None
        t["turns"] = []
        t["wall_s"] = 0.0
        t["turns_used"] = 0
        t["total_prompt_tokens"] = 0
        t["total_cached_tokens"] = 0
    p5.write_text(json.dumps(trials))
    # oq6e: swap growth + a panic + over-threshold wired in one context step
    p6 = results_dir / "qwen4-35b-a3b-oq6e" / "context.json"
    ctx = json.loads(p6.read_text())
    ctx[-1].update(swap_delta_mb=512.0, panics_delta=1, peak_wired_gb=51.0, pressure_level="critical")
    p6.write_text(json.dumps(ctx))

    cards = {c.model_id: c for c in generate_all_reports(models_dir, results_dir, hardware={})}
    _assert_outputs(results_dir, PROFILES)
    q5, q6 = cards["qwen4-35b-a3b-oq5e"], cards["qwen4-35b-a3b-oq6e"]
    assert q5.reverse_test_pass_rate is None
    assert q5.solved_tasks_per_hour == 0.0
    assert q5.schema_violation_rate == 0.0
    assert q5.swap_mb_total == 0.0 and q5.panics_total == 0
    assert q6.swap_mb_total == 512.0 and q6.panics_total == 1
    assert q6.max_healthy_ctx_tokens == 196608
    assert "UNSAFE" in q6.verdict
    lb = (results_dir / "LEADERBOARD.md").read_text()
    assert "**Recommended: `qwen4-35b-a3b-oq5e`**" in lb  # oq6e excluded by health invariants
    assert "Excluded" in lb
    assert "n/a" in (results_dir / "cards" / "qwen4-35b-a3b-oq5e.md").read_text()


def test_sparse_and_malformed_inputs(tmp_path: Path) -> None:
    models_dir, results_dir = _setup(tmp_path, {"qwen4-35b-a3b-oq5e": "A"}, hardware_file=False)
    # Wrapped JSON object with missing fields, plus an unknown model with no toml.
    write_json(results_dir / "qwen4-35b-a3b-oq5e" / "context.json",
               {"points": [{"model_id": "x", "target_tokens": 65536, "ok": True, "cold_ttft_s": 30.0,
                            "cold_prefill_tps": 2100.0, "peak_wired_gb": 33.0}, "garbage"]})
    (results_dir / "qwen4-35b-a3b-oq5e" / "agentic.json").write_text("{not json")
    write_json(results_dir / "mystery-model" / "agentic.json",
               [{"task_id": "t1", "category": "data", "passed": False, "failure_class": "none", "wall_s": 60}])

    cards = {c.model_id: c for c in generate_all_reports(models_dir, results_dir)}
    _assert_outputs(results_dir, ["qwen4-35b-a3b-oq5e", "mystery-model"])
    assert cards["qwen4-35b-a3b-oq5e"].cold_ttft_64k_s == 30.0
    assert cards["qwen4-35b-a3b-oq5e"].hardware == {}
    m = cards["mystery-model"]
    assert m.repo_id == "unknown" and m.tasks_total == 1 and m.pass_at_1 == 0.0
    assert m.failure_taxonomy["verification"] == 1  # unclassified failure counts as verification
    assert m.quality_per_gb == 0.0  # no peak wired recorded -> no ZeroDivisionError


def test_no_results_at_all(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    shutil.copy(REPO_MODELS / "qwen4-35b-a3b-oq6e.toml", models_dir)
    results_dir = tmp_path / "results"
    assert generate_all_reports(models_dir, results_dir) == []
    for name in CHARTS:
        _assert_png(results_dir / "charts" / f"{name}.png")
    assert "No evaluated configuration" in (results_dir / "LEADERBOARD.md").read_text()
    assert (results_dir / "REPORT.html").is_file()


def test_max_subagents_envelope_is_monotone() -> None:
    mk = lambda n, ev, sz="2GB": ConcurrencyPoint(  # noqa: E731
        model_id="m", n_concurrent=n, prompt_prefix_tokens=0, hot_cache_max_size=sz, all_ok=True, ok_count=n,
        hot_cache_evictions=ev, hot_cache_hits=0, hot_cache_promotions=0, hot_cache_size_bytes=0, hot_cache_max_bytes=0,
        ssd_evictions=0, ssd_loads=0, ssd_saves=0, ssd_write_drops=0, ssd_inline_write_fallbacks=0,
        gdn_checkpoint_loads=0, gdn_checkpoint_walkbacks=0, pressure_level_peak="normal", pressure_shrink_events=0,
        mtp_parked=False, turn1_ttft_p50_s=0, turn1_ttft_p95_s=0, turn2_ttft_p50_s=0, turn2_ttft_p95_s=0,
        turn2_ttft_p99_s=0, turn2_cached_frac_mean=0, per_agent_decode_tps_mean=0, aggregate_decode_tps=0,
        peak_wired_gb=30, peak_omlx_footprint_gb=30, swap_delta_mb=0, panics_delta=0,
    )
    # A transient eviction at N=4 caps the envelope even if N=6 happened to be clean.
    pts = [mk(1, 0), mk(2, 0), mk(4, 3), mk(6, 0)]
    assert report.max_subagents_no_purge(pts, "2GB") == 2
    assert report.max_subagents_no_purge(pts, "8GB") is None
    assert report.max_subagents_no_purge([mk(1, 5)], "2GB") == 0
