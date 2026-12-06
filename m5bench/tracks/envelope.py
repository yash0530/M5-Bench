"""Track D — Joint Subagent × Context Operating Envelope & Staggered SSD-Spill Stress Test.

Sweeps two complementary regimes under a bounded 8 GB hot RAM cache and expanded
paged SSD cache:

1. **Burst (shared prefix)**: ``N in (2, 4, 8)`` concurrent sessions sharing a
   large repository prefix across ``context_tokens in (32K, 64K, 128K, 256K)``,
   advancing context until rejection, memory cap, or unhealthy swap/panic.
2. **Staggered SSD-spill (independent sessions, zero shared prefix)**: ``N=8``
   independent deep sessions gated by ``asyncio.Semaphore(max_in_flight)`` for
   ``max_in_flight in (1, 2)`` across two full rounds so Round 2 measures true
   SSD-spill reload TTFT and cache hit fraction vs cold re-prefill.
"""
from __future__ import annotations

import asyncio
import random
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ..hardware import compute_swap_delta_mb, detect_wired_limits
from ..schema import EnvelopePoint, ModelSpec, write_json
from ..server import cache_counters_from_stats, counter_delta, normalize_pressure
from . import (
    HostProbes,
    ServerLike,
    StreamResult,
    TelemetryPoller,
    chat_payload,
    estimate_tokens,
    mean,
    percentile,
    results_dir,
    stream_chat,
)
from .concurrency import build_agent_suffix, build_shared_prefix

DEFAULT_BURST_NS = [2, 4, 8]
DEFAULT_CONTEXTS = [32_768, 65_536, 131_072, 262_144]
DEFAULT_STAGGERED_IN_FLIGHT = [1, 2]


def resolve_ssd_cache_size(path: Path | str | None = None) -> str:
    """Auto-size SSD cache to 80GB if free disk >= 140 GB, else 40GB."""
    probe = Path(path or "/tmp").expanduser()
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        free_gb = shutil.disk_usage(probe).free / 1024**3
    except OSError:
        free_gb = 0.0
    return "80GB" if free_gb >= 140.0 else "40GB"


def context_label(tokens: int) -> str:
    return f"{round(tokens / 1024)}K" if tokens >= 1024 else str(tokens)


def cell_label(mode: str, prefix_mode: str, n_sessions: int, max_in_flight: int, context_tokens: int) -> str:
    pfx = "shared" if prefix_mode == "shared" else "indep"
    return f"{mode}:{pfx}:N{n_sessions}:M{max_in_flight}:{context_label(context_tokens)}"


@dataclass
class EnvelopeConfig:
    burst_ns: list[int] = field(default_factory=lambda: list(DEFAULT_BURST_NS))
    contexts: list[int] = field(default_factory=lambda: list(DEFAULT_CONTEXTS))
    staggered_n: int = 8
    staggered_in_flight: list[int] = field(default_factory=lambda: list(DEFAULT_STAGGERED_IN_FLIGHT))
    rounds: int = 2
    hot_cache_max_size: str = "8GB"
    paged_ssd_cache_max_size: str | None = None
    reasoning_effort: str = "off"
    preserve_thinking: bool | None = None
    max_tokens: int = 48
    chars_per_token: float = 3.6
    hard_stop_wired_gb: float | None = None
    swap_pressure_abort_mb: float = 8.0
    swap_pressure_wired_gb: float = 45.0
    swap_abort_mb: float = 512.0
    request_timeout_s: float = 1800.0
    poll_interval_s: float = 0.5
    seed: int = 7777
    transport: httpx.AsyncBaseTransport | None = None
    probes: HostProbes = field(default_factory=HostProbes)


def build_independent_prompt(
    session_idx: int,
    target_tokens: int,
    *,
    seed: int = 7777,
    chars_per_token: float = 3.6,
) -> list[dict[str, str]]:
    """Build a per-session prompt with ZERO shared prefix from token 0."""
    rng = random.Random(seed * 10_007 + target_tokens * 31 + session_idx)
    salt = f"{rng.getrandbits(64):016x}"
    sys_msg = (
        f"[Independent Session {session_idx} | salt={salt} | target_ctx={target_tokens}] "
        f"You are analyzing isolated shard-{session_idx}-{salt[:8]} telemetry logs."
    )
    budget_chars = max(256, int(target_tokens * chars_per_token) - len(sys_msg))
    chunks: list[str] = [
        f"SESSION_START id={session_idx} nonce={salt} ctx={target_tokens}\n"
    ]
    cur = len(chunks[0])
    # Pre-build a few unique blocks per session so 8 × 256K constructs in <0.2s
    # while ensuring every session starts uniquely and repeats distinct blocks.
    block_idx = 0
    while cur < budget_chars:
        blk = (
            f"[S{session_idx}:{salt[:6]}:#{block_idx:05d}] "
            f"metric=lat_p99_{rng.randint(10, 999)}ms shard={rng.randint(0, 511)} "
            f"key={rng.getrandbits(48):012x} status=ok delta={rng.randint(-99, 99)}\n"
        )
        chunks.append(blk)
        cur += len(blk)
        block_idx += 1
    chunks.append(f"\nConfirm receipt for session {session_idx} ({salt[:6]}) in one short sentence.")
    return [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": "".join(chunks)},
    ]


def build_shared_prompt(
    session_idx: int,
    shared_prefix: str,
    suffix_tokens: int,
    *,
    seed: int,
) -> list[dict[str, str]]:
    suffix = build_agent_suffix(session_idx, suffix_tokens, seed=seed)
    return [
        {"role": "system", "content": shared_prefix},
        {"role": "user", "content": suffix},
    ]


def _is_prefill_rejected(res: StreamResult) -> bool:
    if res.ok:
        return False
    err_low = (res.error or "").lower()
    if "too large for available memory" in err_low or "prefillmemoryexceeded" in err_low:
        return True
    return res.status_code in (400, 507, 429)


def _is_pressured_swap(
    swap_delta_mb: float,
    peak_wired_gb: float,
    pressure_level_peak: str,
    vm_pressure_after: str,
    cfg: EnvelopeConfig,
) -> bool:
    if swap_delta_mb > cfg.swap_abort_mb:
        return True
    if swap_delta_mb > cfg.swap_pressure_abort_mb:
        if peak_wired_gb >= cfg.swap_pressure_wired_gb:
            return True
        if normalize_pressure(pressure_level_peak) != "normal":
            return True
        if normalize_pressure(vm_pressure_after) != "normal":
            return True
    return False


def classify_zone(
    *,
    panics_delta: int,
    pressured_swap: bool,
    peak_wired_gb: float,
    hard_stop_wired_gb: float,
    prefill_rejected_count: int,
    all_ok: bool,
    prefill_throttled_events: int,
    pressure_level_peak: str,
    hot_cache_evictions: int,
    ssd_loads: int,
) -> str:
    """Classify operating zone with strict precedence: unsafe > rejected > throttled > ssd_spill > hot_ram."""
    if panics_delta > 0 or pressured_swap or peak_wired_gb > hard_stop_wired_gb:
        return "unsafe"
    if prefill_rejected_count > 0 or not all_ok:
        return "rejected"
    if prefill_throttled_events > 0 or str(pressure_level_peak or "").lower() not in ("normal", "ok", ""):
        return "throttled"
    if hot_cache_evictions > 0 or ssd_loads > 0:
        return "ssd_spill"
    return "hot_ram"


async def _run_bounded(
    client: httpx.AsyncClient,
    payloads: list[dict[str, Any]],
    max_in_flight: int,
    timeout_s: float,
    cancel_event: asyncio.Event | None = None,
) -> tuple[list[StreamResult], float]:
    sem = asyncio.Semaphore(max(1, max_in_flight))
    gate = asyncio.Event()

    async def one(payload: dict[str, Any]) -> StreamResult:
        await gate.wait()
        async with sem:
            if cancel_event is not None and cancel_event.is_set():
                return StreamResult(ok=False, error="cancelled: host health watchdog")
            return await stream_chat(client, payload, timeout_s=timeout_s, cancel_event=cancel_event)

    tasks = [asyncio.create_task(one(p)) for p in payloads]
    await asyncio.sleep(0)
    t0 = time.perf_counter()
    gate.set()
    results = await asyncio.gather(*tasks)
    return list(results), time.perf_counter() - t0


async def measure_cell(
    server: ServerLike,
    spec: ModelSpec,
    *,
    mode: str,
    prefix_mode: str,
    n_sessions: int,
    max_in_flight: int,
    context_tokens: int,
    cfg: EnvelopeConfig,
    shared_prefix: str | None = None,
) -> tuple[EnvelopePoint, bool]:
    """Measure one (mode, n_sessions, max_in_flight, context_tokens) cell.

    Returns ``(point, fatal_host_abort)`` where ``fatal_host_abort`` is True on
    kernel panics or pressured swap growth.
    """
    preserve = spec.preserve_thinking if cfg.preserve_thinking is None else cfg.preserve_thinking
    hard_stop = cfg.hard_stop_wired_gb if cfg.hard_stop_wired_gb is not None else detect_wired_limits()[1]

    for fn in (server.clear_hot_cache, server.clear_ssd_cache):
        try:
            await asyncio.to_thread(fn)
        except Exception:  # noqa: BLE001
            pass

    if prefix_mode == "shared":
        suffix_tokens = min(2_048, max(512, context_tokens // 8))
        pfx = shared_prefix if shared_prefix is not None else build_shared_prefix(
            max(1024, context_tokens - suffix_tokens), seed=cfg.seed + context_tokens
        )
        session_msgs = [
            build_shared_prompt(i, pfx, suffix_tokens, seed=cfg.seed + context_tokens)
            for i in range(n_sessions)
        ]
    else:
        session_msgs = [
            build_independent_prompt(
                i, context_tokens, seed=cfg.seed, chars_per_token=cfg.chars_per_token
            )
            for i in range(n_sessions)
        ]

    stats_before = cache_counters_from_stats(await asyncio.to_thread(server.get_admin_stats), server.model_id)
    mem_before = await asyncio.to_thread(cfg.probes.mem)
    panics_before = await asyncio.to_thread(cfg.probes.panics)
    log_off = await asyncio.to_thread(server.log_offset)

    poller = TelemetryPoller(
        server, cfg.probes, cfg.poll_interval_s, hard_stop_wired_gb=hard_stop
    )

    r1_results: list[StreamResult] = []
    r2_results: list[StreamResult] = []
    r2_wall = 0.0

    async with httpx.AsyncClient(
        base_url=server.base_url, transport=cfg.transport, timeout=cfg.request_timeout_s
    ) as client:
        async with poller:
            r1_payloads = [
                chat_payload(
                    server.model_id,
                    msgs,
                    max_tokens=cfg.max_tokens,
                    reasoning_effort=cfg.reasoning_effort,
                    preserve_thinking=preserve,
                )
                for msgs in session_msgs
            ]
            r1_results, r1_wall = await _run_bounded(
                client, r1_payloads, max_in_flight, cfg.request_timeout_s, cancel_event=poller.tripped
            )

            if cfg.rounds >= 2 and not poller.tripped.is_set():
                r2_payloads: list[dict[str, Any]] = []
                for i, (msgs, r1) in enumerate(zip(session_msgs, r1_results)):
                    if not r1.ok:
                        continue
                    msgs_r2 = msgs + [
                        r1.assistant_message(preserve),
                        {"role": "user", "content": f"Round 2 follow-up for session {i}: reply OK."},
                    ]
                    r2_payloads.append(
                        chat_payload(
                            server.model_id,
                            msgs_r2,
                            max_tokens=cfg.max_tokens,
                            reasoning_effort=cfg.reasoning_effort,
                            preserve_thinking=preserve,
                        )
                    )
                if r2_payloads:
                    r2_results, r2_wall = await _run_bounded(
                        client, r2_payloads, max_in_flight, cfg.request_timeout_s, cancel_event=poller.tripped
                    )

    stats_after = cache_counters_from_stats(await asyncio.to_thread(server.get_admin_stats), server.model_id)
    mem_after = await asyncio.to_thread(cfg.probes.mem)
    panics_after = await asyncio.to_thread(cfg.probes.panics)
    log_ev = await asyncio.to_thread(server.scan_log_since, log_off)
    delta = counter_delta(stats_before, stats_after)
    peaks = poller.peaks

    total_requests = n_sessions * cfg.rounds
    all_results = r1_results + r2_results
    ok_requests = sum(1 for r in all_results if r.ok)
    all_ok = ok_requests == total_requests and not poller.tripped.is_set()
    prefill_rejected_count = sum(1 for r in all_results if _is_prefill_rejected(r))

    r1_ok = [r for r in r1_results if r.ok]
    r2_ok = [r for r in r2_results if r.ok]
    decode_src = r2_ok or r1_ok
    decode_wall = r2_wall if r2_ok else r1_wall
    decode_rates = [r.decode_tps for r in decode_src if r.decode_tps]
    total_completion = sum(r.completion_tokens for r in decode_src)

    peak_wired_gb = round(peaks.peak_wired_gb, 2)
    swap_delta_mb = compute_swap_delta_mb(mem_before, mem_after)
    panics_delta = max(0, panics_after - panics_before)
    pressured_swap = _is_pressured_swap(
        swap_delta_mb, peak_wired_gb, peaks.pressure_level_peak, mem_after.vm_pressure, cfg
    )

    stopped_reason = ""
    if panics_delta > 0:
        stopped_reason = "kernel_panic"
    elif pressured_swap:
        stopped_reason = f"pressured_swap_mb={swap_delta_mb}"
    elif poller.tripped.is_set():
        stopped_reason = poller.trip_reason
    elif peak_wired_gb >= hard_stop:
        stopped_reason = f"wired_gb={peak_wired_gb:.2f}>={hard_stop}"
    elif prefill_rejected_count > 0:
        stopped_reason = f"prefill_rejected={prefill_rejected_count}"
    elif not all_ok:
        stopped_reason = f"incomplete_requests={ok_requests}/{total_requests}"

    zone = classify_zone(
        panics_delta=panics_delta,
        pressured_swap=pressured_swap,
        peak_wired_gb=peak_wired_gb,
        hard_stop_wired_gb=hard_stop,
        prefill_rejected_count=prefill_rejected_count,
        all_ok=all_ok,
        prefill_throttled_events=log_ev.prefill_throttled_events,
        pressure_level_peak=peaks.pressure_level_peak,
        hot_cache_evictions=delta["hot_cache_evictions"],
        ssd_loads=delta["loads"],
    )

    point = EnvelopePoint(
        model_id=spec.id,
        mode=mode,
        prefix_mode=prefix_mode,
        n_sessions=n_sessions,
        max_in_flight=max_in_flight,
        context_tokens=context_tokens,
        label=cell_label(mode, prefix_mode, n_sessions, max_in_flight, context_tokens),
        rounds=cfg.rounds,
        ok_requests=ok_requests,
        total_requests=total_requests,
        all_ok=all_ok,
        prefill_rejected_count=prefill_rejected_count,
        prefill_throttled_events=log_ev.prefill_throttled_events,
        hot_cache_evictions=delta["hot_cache_evictions"],
        ssd_loads=delta["loads"],
        ssd_saves=delta["saves"],
        ssd_evictions=delta["evictions"],
        round1_ttft_p50_s=round(percentile([r.ttft_s for r in r1_ok], 50), 4),
        round2_ttft_p50_s=round(percentile([r.ttft_s for r in r2_ok], 50), 4),
        round2_ttft_p95_s=round(percentile([r.ttft_s for r in r2_ok], 95), 4),
        round2_cached_frac_mean=round(mean([r.cached_frac for r in r2_ok]), 4),
        per_agent_decode_tps_mean=round(mean(decode_rates), 2),
        aggregate_decode_tps=round(total_completion / decode_wall, 2) if decode_wall > 0 else 0.0,
        peak_wired_gb=peak_wired_gb,
        peak_omlx_footprint_gb=round(peaks.peak_omlx_footprint_gb, 2),
        pressure_level_peak=peaks.pressure_level_peak,
        swap_delta_mb=swap_delta_mb,
        panics_delta=panics_delta,
        zone=zone,
        stopped_reason=stopped_reason,
    )
    fatal = panics_delta > 0 or pressured_swap
    return point, fatal


async def run_envelope_suite(
    server: ServerLike,
    spec: ModelSpec,
    cfg: EnvelopeConfig,
    *,
    log: Any = print,
) -> list[EnvelopePoint]:
    """Run Sweep 1 (Burst shared prefix) and Sweep 2 (Staggered independent SSD-spill)."""
    points: list[EnvelopePoint] = []
    contexts = sorted(set(cfg.contexts))
    shared_prefixes = {
        ctx: build_shared_prefix(
            max(1024, ctx - min(2_048, max(512, ctx // 8))),
            seed=cfg.seed + ctx,
        )
        for ctx in contexts
    }

    # Sweep 1: Burst (shared prefix, max_in_flight = N)
    fatal_abort = False
    for n in sorted(set(cfg.burst_ns)):
        if fatal_abort:
            break
        for ctx in contexts:
            pt, fatal = await measure_cell(
                server,
                spec,
                mode="burst",
                prefix_mode="shared",
                n_sessions=n,
                max_in_flight=n,
                context_tokens=ctx,
                cfg=cfg,
                shared_prefix=shared_prefixes[ctx],
            )
            points.append(pt)
            log(
                f"[envelope] {pt.label} ok={pt.ok_requests}/{pt.total_requests} zone={pt.zone} "
                f"evict={pt.hot_cache_evictions} ssd_loads={pt.ssd_loads} r2_ttft_p50={pt.round2_ttft_p50_s}s "
                f"wired={pt.peak_wired_gb}GB swapΔ={pt.swap_delta_mb}MB"
                + (f" STOP({pt.stopped_reason})" if pt.stopped_reason else "")
            )
            if fatal:
                fatal_abort = True
                break
            if pt.stopped_reason:
                break

    # Sweep 2: Staggered SSD-spill (independent sessions, zero shared prefix, N=8)
    if not fatal_abort and cfg.staggered_n > 0:
        for m in sorted(set(cfg.staggered_in_flight)):
            if fatal_abort:
                break
            for ctx in contexts:
                pt, fatal = await measure_cell(
                    server,
                    spec,
                    mode="staggered",
                    prefix_mode="independent",
                    n_sessions=cfg.staggered_n,
                    max_in_flight=m,
                    context_tokens=ctx,
                    cfg=cfg,
                )
                points.append(pt)
                log(
                    f"[envelope] {pt.label} ok={pt.ok_requests}/{pt.total_requests} zone={pt.zone} "
                    f"evict={pt.hot_cache_evictions} ssd_loads={pt.ssd_loads} "
                    f"r2_ttft_p50={pt.round2_ttft_p50_s}s r2_cached={pt.round2_cached_frac_mean:.2f} "
                    f"wired={pt.peak_wired_gb}GB swapΔ={pt.swap_delta_mb}MB"
                    + (f" STOP({pt.stopped_reason})" if pt.stopped_reason else "")
                )
                if fatal:
                    fatal_abort = True
                    break
                if pt.stopped_reason:
                    break

    return points


def run_envelope_track(
    spec: ModelSpec,
    cfg: EnvelopeConfig | None = None,
    *,
    server: ServerLike | None = None,
    port: int = 8099,
    base_dir: Path | None = None,
    results_root: Path | str = "results",
    log: Any = print,
) -> list[EnvelopePoint]:
    """Start isolated oMLX server (8GB hot cache, expanded SSD cache), run Track D, write envelope.json."""
    from ..server import DEFAULT_BASE_DIR, OMLXServerManager

    cfg = cfg or EnvelopeConfig()
    if server is not None:
        points = asyncio.run(run_envelope_suite(server, spec, cfg, log=log))
    else:
        bd = Path(base_dir or DEFAULT_BASE_DIR) / f"{spec.id}-envelope"
        ssd_size = cfg.paged_ssd_cache_max_size or resolve_ssd_cache_size(bd.parent)
        max_n = max([spec.max_concurrent_requests, *cfg.burst_ns, *cfg.staggered_in_flight])
        mgr = OMLXServerManager(
            spec,
            port=port,
            base_dir=bd,
            hot_cache_max_size=cfg.hot_cache_max_size,
            paged_ssd_cache_max_size=ssd_size,
            max_concurrent_requests=max_n,
        )
        with mgr:
            points = asyncio.run(run_envelope_suite(mgr, spec, cfg, log=log))
    out = results_dir(spec.id, results_root) / "envelope.json"
    write_json(out, points)
    log(f"[envelope] recorded {len(points)} cell(s) → {out}")
    return points
