"""Track A — Subagent Concurrency & Cache Purge.

For each concurrency level N, simulate N coding subagents that share one large
repository prefix (system prompt) and each carry their own task suffix:

1. Purge hot + SSD caches, warm the shared prefix once, snapshot baselines.
2. Turn 1: N parallel streaming requests (prefix + agent-specific suffix).
3. Turn 2: N parallel follow-ups (prefix + suffix + own Turn-1 answer + new
   user message). A healthy server serves Turn 2 almost entirely from cache.
4. Record TTFT percentiles, cached fractions, decode rates, cache counter
   deltas (evictions/loads/...), log events (MTP parking, pressure shrinks),
   peak wired / oMLX footprint / pressure, swap and panic deltas.

``max_subagents_no_purge`` is the largest N such that N and every smaller
measured N were fully healthy (see :func:`point_is_no_purge`).
"""
from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ..hardware import compute_swap_delta_mb
from ..schema import ConcurrencyPoint, ModelSpec, write_json
from ..server import cache_counters_from_stats, counter_delta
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

DEFAULT_NS = [1, 2, 3, 4, 6, 8]


@dataclass
class ConcurrencyConfig:
    ns: list[int] = field(default_factory=lambda: list(DEFAULT_NS))
    prefix_tokens: int = 20_000
    suffix_tokens: int = 4_000
    turn1_max_tokens: int = 384
    turn2_max_tokens: int = 256
    reasoning_effort: str | None = None  # None → spec.reasoning_effort
    preserve_thinking: bool | None = None  # None → spec.preserve_thinking
    request_timeout_s: float = 1800.0
    poll_interval_s: float = 0.5
    seed: int = 1234
    # Stop sweeping higher N once the host shows these symptoms.
    stop_on_swap: bool = True
    stop_on_hard_pressure: bool = True
    hard_stop_wired_gb: float = 47.5
    transport: httpx.AsyncBaseTransport | None = None  # test injection
    probes: HostProbes = field(default_factory=HostProbes)


# ---------------------------------------------------------------------------
# Deterministic prompt construction
# ---------------------------------------------------------------------------

_MODULES = [
    "billing", "inventory", "auth", "scheduler", "telemetry", "search", "ledger",
    "shipping", "catalog", "notifications", "payments", "reporting", "gateway",
    "storage", "metrics", "sessions", "pricing", "audit", "webhooks", "exports",
]
_VERBS = ["load", "parse", "validate", "merge", "flush", "resolve", "compute", "render", "sync", "index"]
_NOUNS = ["record", "batch", "window", "token", "ledger_entry", "manifest", "shard", "snapshot", "quota", "cursor"]


def _gen_module(rng: random.Random, pkg: str, idx: int) -> str:
    cls = f"{pkg.title().replace('_', '')}Service{idx}"
    lines = [
        f"# file: src/{pkg}/service_{idx}.py",
        f'"""{pkg} service #{idx}: coordinates {rng.choice(_NOUNS)} lifecycles."""',
        "from __future__ import annotations",
        "",
        "import dataclasses",
        "from typing import Iterable",
        "",
        f"MAX_{pkg.upper()}_RETRIES = {rng.randint(2, 9)}",
        f"DEFAULT_{pkg.upper()}_WINDOW = {rng.randint(16, 4096)}",
        "",
        "@dataclasses.dataclass",
        f"class {cls}Config:",
        f"    shard_count: int = {rng.randint(1, 64)}",
        f"    timeout_ms: int = {rng.randint(50, 30000)}",
        f"    strict: bool = {rng.choice(['True', 'False'])}",
        "",
        f"class {cls}:",
        f'    """Owns the {pkg} {rng.choice(_NOUNS)} pipeline (v{rng.randint(1, 9)}.{rng.randint(0, 20)})."""',
        "",
        f"    def __init__(self, config: {cls}Config) -> None:",
        "        self.config = config",
        "        self._cache: dict[str, int] = {}",
        "",
    ]
    for _ in range(rng.randint(4, 8)):
        verb, noun = rng.choice(_VERBS), rng.choice(_NOUNS)
        k = rng.randint(2, 97)
        lines += [
            f"    def {verb}_{noun}(self, items: Iterable[int], limit: int = {k}) -> list[int]:",
            f'        """{verb.title()} {noun} values; rejects entries above {k * 13}."""',
            "        out: list[int] = []",
            "        for i, item in enumerate(items):",
            "            if i >= limit:",
            "                break",
            f"            if item > {k * 13} and self.config.strict:",
            f"                raise ValueError('{pkg}.{verb}_{noun}: value out of range')",
            f"            out.append((item * {rng.randint(3, 31)}) % {rng.randint(101, 9973)})",
            f"        self._cache['{verb}_{noun}'] = len(out)",
            "        return out",
            "",
        ]
    return "\n".join(lines)


def build_shared_prefix(target_tokens: int = 20_000, seed: int = 1234) -> str:
    """Deterministic synthetic repository dump of ~``target_tokens`` tokens."""
    rng = random.Random(seed)
    header = (
        "You are a senior engineer subagent working inside the `acme-platform` monorepo.\n"
        "The full repository snapshot follows. Answer precisely and reference file paths.\n\n"
    )
    parts = [header]
    total = estimate_tokens(header)
    idx = 0
    while total < target_tokens:
        pkg = _MODULES[idx % len(_MODULES)]
        mod = _gen_module(rng, pkg, idx)
        parts.append(mod + "\n\n")
        total += estimate_tokens(mod) + 1
        idx += 1
    return "".join(parts)


def build_agent_suffix(agent_idx: int, target_tokens: int = 4_000, seed: int = 1234) -> str:
    """Unique per-agent task brief + scratch notes of ~``target_tokens`` tokens."""
    rng = random.Random(seed * 1009 + agent_idx)
    pkg = _MODULES[agent_idx % len(_MODULES)]
    head = (
        f"## Subagent {agent_idx} assignment (ticket ACME-{4000 + agent_idx})\n"
        f"Audit the `{pkg}` package for off-by-one bugs in limit handling and propose a minimal patch.\n"
        "Context notes collected by the orchestrator for this subagent only:\n"
    )
    notes = [head]
    total = estimate_tokens(head)
    n = 0
    while total < target_tokens:
        verb, noun = rng.choice(_VERBS), rng.choice(_NOUNS)
        line = (
            f"- note {agent_idx}.{n}: `{verb}_{noun}` in src/{pkg}/service_{rng.randint(0, 40)}.py "
            f"observed {rng.randint(1, 999)} items with limit={rng.randint(1, 97)} on shard {rng.randint(0, 63)}; "
            f"trace id {rng.getrandbits(48):012x}.\n"
        )
        notes.append(line)
        total += estimate_tokens(line)
        n += 1
    notes.append("\nReply with a short plan (max 5 bullets) before any code.")
    return "".join(notes)


TURN2_USER = "Good. Now give the exact unified diff for your first bullet only, nothing else."


def agent_turn1_messages(prefix: str, suffix: str) -> list[dict[str, Any]]:
    return [{"role": "system", "content": prefix}, {"role": "user", "content": suffix}]


# ---------------------------------------------------------------------------
# Health criteria
# ---------------------------------------------------------------------------


def point_is_no_purge(p: ConcurrencyPoint) -> bool:
    return (
        p.all_ok
        and p.hot_cache_evictions == 0
        and p.pressure_level_peak == "normal"
        and p.swap_delta_mb == 0
        and p.panics_delta == 0
    )


def max_subagents_no_purge(points: list[ConcurrencyPoint], hot_cache_max_size: str | None = None) -> int:
    """Largest N with a contiguous healthy run from the smallest measured N."""
    pts = sorted(
        (p for p in points if hot_cache_max_size is None or p.hot_cache_max_size == hot_cache_max_size),
        key=lambda p: p.n_concurrent,
    )
    best = 0
    for p in pts:
        if not point_is_no_purge(p):
            break
        best = p.n_concurrent
    return best


# ---------------------------------------------------------------------------
# Measurement
# ---------------------------------------------------------------------------


async def _fire_parallel(
    client: httpx.AsyncClient,
    payloads: list[dict[str, Any]],
    timeout_s: float,
) -> tuple[list[StreamResult], float]:
    sem = asyncio.Semaphore(len(payloads))
    start_gate = asyncio.Event()

    async def one(p: dict[str, Any]) -> StreamResult:
        async with sem:
            await start_gate.wait()
            return await stream_chat(client, p, timeout_s=timeout_s)

    tasks = [asyncio.create_task(one(p)) for p in payloads]
    await asyncio.sleep(0)
    t0 = time.perf_counter()
    start_gate.set()
    results = await asyncio.gather(*tasks)
    return list(results), time.perf_counter() - t0


async def measure_point(
    server: ServerLike,
    spec: ModelSpec,
    n: int,
    prefix: str,
    cfg: ConcurrencyConfig,
    hot_cache_label: str,
) -> ConcurrencyPoint:
    effort = cfg.reasoning_effort or spec.reasoning_effort
    preserve = spec.preserve_thinking if cfg.preserve_thinking is None else cfg.preserve_thinking
    errors: list[str] = []

    # 1. purge + warm shared prefix + baselines
    for fn in (server.clear_hot_cache, server.clear_ssd_cache):
        try:
            await asyncio.to_thread(fn)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"cache clear failed: {exc}")

    suffixes = [build_agent_suffix(i, cfg.suffix_tokens, cfg.seed) for i in range(n)]
    async with httpx.AsyncClient(base_url=server.base_url, transport=cfg.transport, timeout=cfg.request_timeout_s) as client:
        warm = await stream_chat(
            client,
            chat_payload(
                server.model_id,
                [{"role": "system", "content": prefix}, {"role": "user", "content": "Reply with OK."}],
                max_tokens=1,
                # Same template kwargs as Turn 1 so the prefix block hashes match.
                reasoning_effort=effort,
                preserve_thinking=preserve,
            ),
            timeout_s=cfg.request_timeout_s,
        )
        if not warm.ok:
            errors.append(f"warmup: {warm.error}")
        prefix_tokens = warm.prompt_tokens or estimate_tokens(prefix)

        stats_before = cache_counters_from_stats(await asyncio.to_thread(server.get_admin_stats), server.model_id)
        mem_before = await asyncio.to_thread(cfg.probes.mem)
        panics_before = await asyncio.to_thread(cfg.probes.panics)
        log_off = await asyncio.to_thread(server.log_offset)

        poller = TelemetryPoller(server, cfg.probes, cfg.poll_interval_s, hard_stop_wired_gb=cfg.hard_stop_wired_gb)
        async with poller:
            # 2. Turn 1
            t1_payloads = [
                chat_payload(server.model_id, agent_turn1_messages(prefix, s), max_tokens=cfg.turn1_max_tokens,
                             reasoning_effort=effort, preserve_thinking=preserve)
                for s in suffixes
            ]
            turn1, _ = await _fire_parallel(client, t1_payloads, cfg.request_timeout_s)

            # 3. Turn 2 (each agent continues its own conversation)
            t2_payloads = []
            for s, r1 in zip(suffixes, turn1):
                msgs = agent_turn1_messages(prefix, s) + [r1.assistant_message(preserve),
                                                         {"role": "user", "content": TURN2_USER}]
                t2_payloads.append(chat_payload(server.model_id, msgs, max_tokens=cfg.turn2_max_tokens,
                                                reasoning_effort=effort, preserve_thinking=preserve))
            turn2, turn2_wall = await _fire_parallel(client, t2_payloads, cfg.request_timeout_s)

    stats_after = cache_counters_from_stats(await asyncio.to_thread(server.get_admin_stats), server.model_id)
    mem_after = await asyncio.to_thread(cfg.probes.mem)
    panics_after = await asyncio.to_thread(cfg.probes.panics)
    log_ev = await asyncio.to_thread(server.scan_log_since, log_off)
    delta = counter_delta(stats_before, stats_after)
    peaks = poller.peaks

    for i, (r1, r2) in enumerate(zip(turn1, turn2)):
        if not r1.ok:
            errors.append(f"agent{i} turn1: {r1.error}")
        if not r2.ok:
            errors.append(f"agent{i} turn2: {r2.error}")
    ok_count = sum(1 for r1, r2 in zip(turn1, turn2) if r1.ok and r2.ok)
    t1_ttft = [r.ttft_s for r in turn1 if r.ok]
    t2_ok = [r for r in turn2 if r.ok]
    t2_ttft = [r.ttft_s for r in t2_ok]
    decode = [r.decode_tps for r in t2_ok if r.decode_tps]
    total_completion = sum(r.completion_tokens for r in t2_ok)

    return ConcurrencyPoint(
        model_id=spec.id,
        n_concurrent=n,
        prompt_prefix_tokens=prefix_tokens,
        hot_cache_max_size=hot_cache_label,
        all_ok=ok_count == n and not any(e.startswith("warmup") for e in errors),
        ok_count=ok_count,
        hot_cache_evictions=delta["hot_cache_evictions"],
        hot_cache_hits=delta["hot_cache_hits"],
        hot_cache_promotions=delta["hot_cache_promotions"],
        hot_cache_size_bytes=stats_after["hot_cache_size_bytes"],
        hot_cache_max_bytes=stats_after["hot_cache_max_bytes"],
        ssd_evictions=delta["evictions"],
        ssd_loads=delta["loads"],
        ssd_saves=delta["saves"],
        ssd_write_drops=delta["ssd_write_drops"],
        ssd_inline_write_fallbacks=delta["ssd_inline_write_fallbacks"],
        gdn_checkpoint_loads=delta["gdn_checkpoint_loads"],
        gdn_checkpoint_walkbacks=delta["gdn_checkpoint_walkbacks"],
        pressure_level_peak=peaks.pressure_level_peak,
        pressure_shrink_events=log_ev.pressure_shrink_events,
        mtp_parked=log_ev.mtp_parked > 0,
        turn1_ttft_p50_s=round(percentile(t1_ttft, 50), 4),
        turn1_ttft_p95_s=round(percentile(t1_ttft, 95), 4),
        turn2_ttft_p50_s=round(percentile(t2_ttft, 50), 4),
        turn2_ttft_p95_s=round(percentile(t2_ttft, 95), 4),
        turn2_ttft_p99_s=round(percentile(t2_ttft, 99), 4),
        turn2_cached_frac_mean=round(mean([r.cached_frac for r in t2_ok]), 4),
        per_agent_decode_tps_mean=round(mean(decode), 2),
        aggregate_decode_tps=round(total_completion / turn2_wall, 2) if turn2_wall > 0 else 0.0,
        peak_wired_gb=round(peaks.peak_wired_gb, 2),
        peak_omlx_footprint_gb=round(peaks.peak_omlx_footprint_gb, 2),
        swap_delta_mb=compute_swap_delta_mb(mem_before, mem_after),
        panics_delta=max(0, panics_after - panics_before),
        errors=errors,
    )


async def run_concurrency_sweep(
    server: ServerLike,
    spec: ModelSpec,
    cfg: ConcurrencyConfig,
    hot_cache_label: str | None = None,
    log: Any = print,
) -> list[ConcurrencyPoint]:
    """Sweep ``cfg.ns`` against an already-running server."""
    label = hot_cache_label or spec.hot_cache_max_size
    prefix = build_shared_prefix(cfg.prefix_tokens, cfg.seed)
    points: list[ConcurrencyPoint] = []
    for n in sorted(set(cfg.ns)):
        p = await measure_point(server, spec, n, prefix, cfg, label)
        points.append(p)
        log(
            f"[concurrency] hot={label} N={n} ok={p.ok_count}/{n} evict={p.hot_cache_evictions} "
            f"pressure={p.pressure_level_peak} swapΔ={p.swap_delta_mb}MB t2_ttft_p50={p.turn2_ttft_p50_s}s "
            f"cached={p.turn2_cached_frac_mean:.2f} agg_tps={p.aggregate_decode_tps}"
        )
        if p.panics_delta > 0:
            log("[concurrency] kernel panic detected — aborting sweep")
            break
        if cfg.stop_on_swap and p.swap_delta_mb > 0:
            log("[concurrency] swap growth detected — stopping sweep before higher N")
            break
        if cfg.stop_on_hard_pressure and p.pressure_level_peak == "hard":
            log("[concurrency] hard memory pressure — stopping sweep before higher N")
            break
        if cfg.hard_stop_wired_gb is not None and p.peak_wired_gb >= cfg.hard_stop_wired_gb:
            log(f"[concurrency] wired {p.peak_wired_gb:.2f} GB >= {cfg.hard_stop_wired_gb} — stopping sweep before higher N")
            break
    return points


def run_concurrency_track(
    spec: ModelSpec,
    cfg: ConcurrencyConfig | None = None,
    *,
    hot_cache_sizes: list[str] | None = None,
    port: int = 8099,
    base_dir: Path | None = None,
    results_root: Path | str = "results",
    log: Any = print,
) -> list[ConcurrencyPoint]:
    """Start one isolated server per hot-cache size, sweep, write concurrency.json."""
    from ..server import DEFAULT_BASE_DIR, OMLXServerManager

    cfg = cfg or ConcurrencyConfig()
    sizes = hot_cache_sizes or [spec.hot_cache_max_size]
    all_points: list[ConcurrencyPoint] = []
    max_n = max(cfg.ns) if cfg.ns else spec.max_concurrent_requests
    for size in sizes:
        bd = Path(base_dir or DEFAULT_BASE_DIR) / f"{spec.id}-hot{size}"
        mgr = OMLXServerManager(spec, port=port, base_dir=bd, hot_cache_max_size=size,
                                max_concurrent_requests=max(max_n, spec.max_concurrent_requests))
        with mgr:
            all_points += asyncio.run(run_concurrency_sweep(mgr, spec, cfg, hot_cache_label=size, log=log))
    out = results_dir(spec.id, results_root) / "concurrency.json"
    write_json(out, all_points)
    for size in sizes:
        log(f"[concurrency] hot={size}: max_subagents_no_purge={max_subagents_no_purge(all_points, size)} → {out}")
    return all_points
