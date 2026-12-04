"""Regression tests for Critical Critic audit fixes before live M5-Bench runs."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from m5bench.cli import build_parser
from m5bench.report import UNHEALTHY_PRESSURE, _point_is_clean, build_bundle
from m5bench.schema import ConcurrencyPoint, ContextPoint, ModelSpec
from m5bench.tracks.agentic import AgenticConfig, ToolExecutor
from m5bench.tracks.concurrency import ConcurrencyConfig
from m5bench.tracks.context import _stopped_point
from m5bench.verifier import Sandbox


def test_stopped_point_does_not_leak_projected_wired(tmp_path: Path) -> None:
    spec = ModelSpec(id="demo-q", repo_id="org/demo", model_path=str(tmp_path))
    p = _stopped_point(spec, 307_200, "projected_wired_gb=51.20", 0.0)
    assert p.peak_wired_gb == 0.0

    bundle = build_bundle(
        spec,
        {},
        conc=[
            ConcurrencyPoint(
                model_id="demo-q",
                n_concurrent=1,
                prompt_prefix_tokens=20_000,
                hot_cache_max_size="2GB",
                all_ok=True,
                ok_count=1,
                hot_cache_evictions=0,
                hot_cache_hits=1,
                hot_cache_promotions=0,
                hot_cache_size_bytes=1024,
                hot_cache_max_bytes=2048,
                ssd_evictions=0,
                ssd_loads=0,
                ssd_saves=0,
                ssd_write_drops=0,
                ssd_inline_write_fallbacks=0,
                gdn_checkpoint_loads=0,
                gdn_checkpoint_walkbacks=0,
                pressure_level_peak="normal",
                pressure_shrink_events=0,
                mtp_parked=False,
                turn1_ttft_p50_s=1.0,
                turn1_ttft_p95_s=1.0,
                turn2_ttft_p50_s=0.1,
                turn2_ttft_p95_s=0.1,
                turn2_ttft_p99_s=0.1,
                turn2_cached_frac_mean=0.95,
                per_agent_decode_tps_mean=40.0,
                aggregate_decode_tps=40.0,
                peak_wired_gb=31.5,
                peak_omlx_footprint_gb=32.0,
                swap_delta_mb=0.0,
                panics_delta=0,
            )
        ],
        ctx=[
            ContextPoint(
                model_id="demo-q",
                target_tokens=65_536,
                label="64K",
                actual_prompt_tokens=65_500,
                ok=True,
                stopped_reason="",
                recall_hits=3,
                recall_total=3,
                matched_tokens=["A", "B", "C"],
                cold_ttft_s=2.0,
                cold_prefill_tps=5000.0,
                warm_ttft_s=0.1,
                warm_cached_tokens=65_000,
                warm_cached_frac=0.99,
                warm_decode_tps=38.0,
                decode_retention_vs_64k=1.0,
                peak_wired_gb=33.0,
                free_gb_min=20.0,
                swap_delta_mb=0.0,
                pressure_level="normal",
                panics_delta=0,
            ),
            _stopped_point(spec, 358_400, "hard_stop_wired_gb", 47.9),
        ],
        agentic=[],
        hardware={},
    )
    assert bundle.card.peak_wired_gb == 33.0
    assert bundle.healthy is True


def test_point_is_clean_requires_normal_pressure() -> None:
    p = ConcurrencyPoint(
        model_id="demo",
        n_concurrent=4,
        prompt_prefix_tokens=20_000,
        hot_cache_max_size="2GB",
        all_ok=True,
        ok_count=4,
        hot_cache_evictions=0,
        hot_cache_hits=4,
        hot_cache_promotions=0,
        hot_cache_size_bytes=100,
        hot_cache_max_bytes=200,
        ssd_evictions=0,
        ssd_loads=0,
        ssd_saves=0,
        ssd_write_drops=0,
        ssd_inline_write_fallbacks=0,
        gdn_checkpoint_loads=0,
        gdn_checkpoint_walkbacks=0,
        pressure_level_peak="hard",
        pressure_shrink_events=0,
        mtp_parked=False,
        turn1_ttft_p50_s=1.0,
        turn1_ttft_p95_s=1.0,
        turn2_ttft_p50_s=0.2,
        turn2_ttft_p95_s=0.3,
        turn2_ttft_p99_s=0.3,
        turn2_cached_frac_mean=0.95,
        per_agent_decode_tps_mean=30.0,
        aggregate_decode_tps=120.0,
        peak_wired_gb=40.0,
        peak_omlx_footprint_gb=40.0,
        swap_delta_mb=0.0,
        panics_delta=0,
    )
    assert not _point_is_clean(p)
    assert "hard" in UNHEALTHY_PRESSURE


def test_doctor_accepts_model_flag_and_configs_have_wired_guard() -> None:
    parser = build_parser()
    ns = parser.parse_args(["doctor", "--model", "models/qwen4-35b-a3b-oq4e.toml"])
    assert ns.model == ["models/qwen4-35b-a3b-oq4e.toml"]
    assert ConcurrencyConfig().hard_stop_wired_gb == 47.5
    assert AgenticConfig().hard_stop_wired_gb == 47.5


def test_sandbox_env_prepends_venv_and_agent_bash_strips_m5_vars(tmp_path: Path) -> None:
    from m5bench.schema import TaskSpec

    task = TaskSpec(
        task_id="t0",
        category="patch_scope",
        difficulty="easy",
        task_dir=tmp_path,
        instruction="fix",
    )
    sb = Sandbox(task=task, root=tmp_path, base_commit="abc")
    sb.workspace.mkdir()
    sb.home.mkdir()
    sb.tmp.mkdir()
    env = sb.env()
    assert env["PATH"].split(":")[0] == str(Path(sys.executable).parent)
    assert "M5BENCH_PRISTINE_DIR" in env

    import time

    exe = ToolExecutor(sb, time.monotonic() + 30)
    out = exe._t_bash('python3 -c "import os, sys; print(sys.executable); print(\'M5_PRISTINE_DIR\' in os.environ, \'M5BENCH_PRISTINE_DIR\' in os.environ)"')
    assert "exit_code=0" in out
    assert "False False" in out
