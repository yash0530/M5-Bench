"""Track B — Healthy Context Envelope.

Walks increasing prompt depths with a deterministic needle-in-a-haystack
engineering corpus (3 needles per depth) and records cold prefill / warm
follow-up latency, recall and host health. The sweep stops *cleanly*:

* before a depth whose projected wired memory would exceed
  ``hard_stop_wired_gb`` (linear extrapolation of wired GB per prompt token),
* immediately (in-flight request cancelled) if wired memory crosses
  ``hard_stop_wired_gb`` or oMLX / kernel pressure reaches ``hard``,
* after any depth that grew swap or produced a kernel panic.
"""
from __future__ import annotations

import asyncio
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ..hardware import compute_swap_delta_mb, detect_wired_limits
from ..schema import ContextPoint, ModelSpec, write_json
from . import (
    HostProbes,
    ServerLike,
    StreamResult,
    TelemetryPoller,
    chat_payload,
    results_dir,
    stream_chat,
)

DEFAULT_DEPTHS = [64_000, 128_000, 200_000, 256_000, 300_000, 358_400, 409_600]
NEEDLE_POSITIONS = (0.15, 0.50, 0.85)


@dataclass
class ContextConfig:
    depths: list[int] = field(default_factory=lambda: list(DEFAULT_DEPTHS))
    hard_stop_wired_gb: float | None = None
    reasoning_effort: str = "low"  # envelope measurement, not reasoning quality
    preserve_thinking: bool | None = None
    cold_max_tokens: int = 1024
    warm_max_tokens: int = 256
    chars_per_token: float = 3.6  # initial guess; recalibrated from usage
    request_timeout_s: float = 3600.0
    poll_interval_s: float = 0.5
    seed: int = 4242
    transport: httpx.AsyncBaseTransport | None = None
    probes: HostProbes = field(default_factory=HostProbes)


@dataclass
class Needle:
    service: str
    code: str

    @property
    def sentence(self) -> str:
        return (
            f"IMPORTANT OPERATIONS FACT: the emergency rollback authorization code for the "
            f"{self.service} service is {self.code}. Do not confuse it with any other code."
        )


def depth_label(tokens: int) -> str:
    return f"{tokens // 1000}K"


_SERVICES = ["orion-billing", "vega-ingest", "lyra-search", "atlas-ledger", "nova-auth",
             "rigel-cache", "sirius-export", "polaris-queue", "draco-metrics", "hydra-gateway"]
_CODE_WORDS = ["KESTREL", "MARLIN", "OSPREY", "PELICAN", "HERON", "FALCON", "CONDOR", "EGRET", "PLOVER", "TERN"]
_TOPICS = ["capacity planning", "incident retrospective", "schema migration", "on-call runbook",
           "latency budget", "cache invalidation", "rollout policy", "disaster recovery drill"]


def make_needles(target_tokens: int, seed: int) -> list[Needle]:
    rng = random.Random(seed * 7919 + target_tokens)
    services = rng.sample(_SERVICES, 3)
    words = rng.sample(_CODE_WORDS, 3)
    return [Needle(s, f"{w}-{rng.randint(1000, 9999)}") for s, w in zip(services, words)]


def _paragraph(rng: random.Random, i: int) -> str:
    topic = rng.choice(_TOPICS)
    svc = rng.choice(_SERVICES)
    return (
        f"Section {i}: {topic} for {svc}. During review {rng.randint(100, 999)} the team measured "
        f"p99 latency of {rng.randint(5, 900)} ms at {rng.randint(1, 80)}k requests per second across "
        f"{rng.randint(2, 64)} shards. Action item AI-{rng.randint(1000, 9999)}: raise the connection pool "
        f"from {rng.randint(8, 64)} to {rng.randint(65, 256)}, re-run the soak test for "
        f"{rng.randint(1, 72)} hours, and record heap usage below {rng.randint(1, 31)} GiB. "
        f"Owner rotation week {rng.randint(1, 52)}; ticket ENG-{rng.randint(10000, 99999)}.\n"
    )


def build_haystack(target_tokens: int, seed: int = 4242, chars_per_token: float = 3.6) -> tuple[str, list[Needle]]:
    """Deterministic engineering corpus of ~``target_tokens`` with 3 planted needles."""
    needles = make_needles(target_tokens, seed)
    rng = random.Random(seed * 31 + target_tokens)
    budget = int(target_tokens * chars_per_token)
    paras: list[str] = []
    size = 0
    i = 0
    while size < budget:
        p = _paragraph(rng, i)
        paras.append(p)
        size += len(p)
        i += 1
    for frac, needle in zip(NEEDLE_POSITIONS, needles):
        paras.insert(int(len(paras) * frac), needle.sentence + "\n")
    return "".join(paras), needles


def build_question(needles: list[Needle]) -> str:
    svcs = ", ".join(n.service for n in needles)
    return (
        "Using only the engineering documents above, list the emergency rollback authorization code "
        f"for each of these services: {svcs}. Answer as `service: CODE` lines and nothing else."
    )


def score_recall(answer: str, needles: list[Needle]) -> list[str]:
    up = (answer or "").upper()
    return [n.code for n in needles if re.search(rf"\b{re.escape(n.code.upper())}\b", up)]


def projected_wired_gb(history: list[tuple[int, float]], target_tokens: int) -> float | None:
    """Linear extrapolation of wired GB from the last two (tokens, wired_gb) points."""
    if len(history) < 2:
        return None
    (t0, w0), (t1, w1) = history[-2], history[-1]
    if t1 <= t0:
        return w1
    slope = max(0.0, (w1 - w0) / (t1 - t0))
    return w1 + slope * (target_tokens - t1)


def _stopped_point(spec: ModelSpec, target: int, reason: str, wired: float = 0.0) -> ContextPoint:
    return ContextPoint(
        model_id=spec.id, target_tokens=target, label=depth_label(target), actual_prompt_tokens=0,
        ok=False, stopped_reason=reason, recall_hits=0, recall_total=3, matched_tokens=[],
        cold_ttft_s=0.0, cold_prefill_tps=0.0, warm_ttft_s=None, warm_cached_tokens=0,
        warm_cached_frac=0.0, warm_decode_tps=None, decode_retention_vs_64k=None,
        peak_wired_gb=round(wired, 2), free_gb_min=0.0, swap_delta_mb=0.0, pressure_level="normal",
        panics_delta=0,
    )


async def _guarded(coro: Any, poller: TelemetryPoller) -> StreamResult | None:
    """Run a request; cancel it (→ server aborts) if the watchdog trips."""
    req = asyncio.create_task(coro)
    trip = asyncio.create_task(poller.tripped.wait())
    done, _ = await asyncio.wait({req, trip}, return_when=asyncio.FIRST_COMPLETED)
    if req in done:
        trip.cancel()
        return req.result()
    req.cancel()
    try:
        await req
    except asyncio.CancelledError:
        pass
    return None


async def run_context_sweep(
    server: ServerLike,
    spec: ModelSpec,
    cfg: ContextConfig,
    log: Any = print,
) -> list[ContextPoint]:
    preserve = spec.preserve_thinking if cfg.preserve_thinking is None else cfg.preserve_thinking
    _, default_hard_stop = detect_wired_limits()
    hard_stop = cfg.hard_stop_wired_gb if cfg.hard_stop_wired_gb is not None else default_hard_stop
    points: list[ContextPoint] = []
    baseline = await asyncio.to_thread(cfg.probes.mem)
    wired_hist: list[tuple[int, float]] = [(0, baseline.wired_gb)]
    cpt = cfg.chars_per_token
    ref_decode: float | None = None

    async with httpx.AsyncClient(base_url=server.base_url, transport=cfg.transport, timeout=cfg.request_timeout_s) as client:
        for target in sorted(cfg.depths):
            proj = projected_wired_gb(wired_hist, target)
            if proj is not None and proj >= hard_stop:
                log(f"[context] {depth_label(target)}: projected wired {proj:.1f} GB ≥ {hard_stop} — stopping")
                points.append(_stopped_point(spec, target, f"projected_wired_gb={proj:.2f}", 0.0))
                break

            doc, needles = build_haystack(target, cfg.seed, cpt)
            cold_msgs = [
                {"role": "system", "content": "You are a precise assistant answering from internal engineering documents."},
                {"role": "user", "content": doc + "\n\n" + build_question(needles)},
            ]
            for fn in (server.clear_hot_cache, server.clear_ssd_cache):
                try:
                    await asyncio.to_thread(fn)
                except Exception as exc:  # noqa: BLE001
                    log(f"[context] cache clear failed: {exc}")
            mem_before = await asyncio.to_thread(cfg.probes.mem)
            panics_before = await asyncio.to_thread(cfg.probes.panics)

            poller = TelemetryPoller(server, cfg.probes, cfg.poll_interval_s, hard_stop_wired_gb=hard_stop)
            cold: StreamResult | None = None
            warm: StreamResult | None = None
            async with poller:
                cold = await _guarded(
                    stream_chat(client, chat_payload(server.model_id, cold_msgs, max_tokens=cfg.cold_max_tokens,
                                                     reasoning_effort=cfg.reasoning_effort, preserve_thinking=preserve),
                                timeout_s=cfg.request_timeout_s),
                    poller,
                )
                if cold is not None and cold.ok:
                    warm_msgs = cold_msgs + [
                        cold.assistant_message(preserve),
                        {"role": "user", "content": f"Repeat only the code for {needles[0].service}."},
                    ]
                    warm = await _guarded(
                        stream_chat(client, chat_payload(server.model_id, warm_msgs, max_tokens=cfg.warm_max_tokens,
                                                         reasoning_effort=cfg.reasoning_effort, preserve_thinking=preserve),
                                    timeout_s=cfg.request_timeout_s),
                        poller,
                    )

            mem_after = await asyncio.to_thread(cfg.probes.mem)
            panics_delta = max(0, (await asyncio.to_thread(cfg.probes.panics)) - panics_before)
            swap_delta = compute_swap_delta_mb(mem_before, mem_after)
            pk = poller.peaks

            stop_reason = ""
            if poller.tripped.is_set():
                stop_reason = poller.trip_reason
            elif panics_delta > 0:
                stop_reason = "kernel_panic"
            elif swap_delta > 0:
                stop_reason = f"swap_delta_mb={swap_delta}"
            elif pk.pressure_level_peak == "hard":
                stop_reason = "pressure_level_hard"
            elif cold is None or not cold.ok:
                stop_reason = f"request_failed: {cold.error if cold else 'cancelled'}"

            matched = score_recall(cold.content if cold else "", needles)
            actual = cold.prompt_tokens if cold else 0
            if actual > 0:
                # Recalibrate chars/token from the real tokenizer count so later
                # depths land on target (system + chat-template overhead is tiny).
                cpt = max(1.0, min(8.0, len(cold_msgs[1]["content"]) / actual))
            warm_decode = warm.decode_tps if warm is not None and warm.ok else None
            if warm_decode and (ref_decode is None or abs(target - 65_536) <= 10_000):
                ref_decode = warm_decode
            retention = round(warm_decode / ref_decode, 4) if warm_decode and ref_decode else None

            point = ContextPoint(
                model_id=spec.id,
                target_tokens=target,
                label=depth_label(target),
                actual_prompt_tokens=actual,
                ok=not stop_reason and len(matched) == len(needles),
                stopped_reason=stop_reason,
                recall_hits=len(matched),
                recall_total=len(needles),
                matched_tokens=matched,
                cold_ttft_s=round(cold.ttft_s, 4) if cold else 0.0,
                cold_prefill_tps=round(cold.prefill_tps or 0.0, 2) if cold else 0.0,
                warm_ttft_s=round(warm.ttft_s, 4) if warm is not None and warm.ok else None,
                warm_cached_tokens=warm.cached_tokens if warm is not None else 0,
                warm_cached_frac=round(warm.cached_frac, 4) if warm is not None else 0.0,
                warm_decode_tps=round(warm_decode, 2) if warm_decode else None,
                decode_retention_vs_64k=retention,
                peak_wired_gb=round(pk.peak_wired_gb, 2),
                free_gb_min=round(pk.free_gb_min, 2),
                swap_delta_mb=swap_delta,
                pressure_level=pk.pressure_level_peak,
                panics_delta=panics_delta,
            )
            points.append(point)
            log(
                f"[context] {point.label}: tokens={actual} recall={point.recall_hits}/3 cold_ttft={point.cold_ttft_s}s "
                f"prefill={point.cold_prefill_tps}tok/s warm_ttft={point.warm_ttft_s} cached={point.warm_cached_frac:.2f} "
                f"wired_peak={point.peak_wired_gb}GB swapΔ={swap_delta} pressure={point.pressure_level}"
                + (f" STOP: {stop_reason}" if stop_reason else "")
            )
            if stop_reason:
                break
            if actual > 0:
                wired_hist.append((actual, pk.peak_wired_gb))
    return points


def max_healthy_context(points: list[ContextPoint]) -> tuple[int, str]:
    """Largest depth reached with every step up to it healthy (recall may be < 3/3)."""
    best, label = 0, "none"
    for p in sorted(points, key=lambda p: p.target_tokens):
        healthy = (not p.stopped_reason) and p.swap_delta_mb == 0 and p.panics_delta == 0 and p.pressure_level != "hard"
        if not healthy:
            break
        best, label = p.actual_prompt_tokens or p.target_tokens, p.label
    return best, label


def run_context_track(
    spec: ModelSpec,
    cfg: ContextConfig | None = None,
    *,
    server: ServerLike | None = None,
    port: int = 8099,
    base_dir: Path | None = None,
    results_root: Path | str = "results",
    log: Any = print,
) -> list[ContextPoint]:
    from ..server import DEFAULT_BASE_DIR, OMLXServerManager

    cfg = cfg or ContextConfig()
    if server is not None:
        points = asyncio.run(run_context_sweep(server, spec, cfg, log=log))
    else:
        mgr = OMLXServerManager(spec, port=port, base_dir=Path(base_dir or DEFAULT_BASE_DIR) / f"{spec.id}-context")
        with mgr:
            points = asyncio.run(run_context_sweep(mgr, spec, cfg, log=log))
    out = results_dir(spec.id, results_root) / "context.json"
    write_json(out, points)
    best, label = max_healthy_context(points)
    log(f"[context] max healthy context: {label} ({best} tokens) → {out}")
    return points
