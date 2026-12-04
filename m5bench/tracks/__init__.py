"""Shared plumbing for M5-Bench tracks: SSE streaming, telemetry polling, stats.

Tracks talk to a *server-like* object (duck-typed; ``OMLXServerManager`` is the
real implementation) exposing::

    model_id, base_url,
    get_admin_stats(), get_admin_activity(), clear_hot_cache(), clear_ssd_cache(),
    log_offset(), scan_log_since(offset) -> LogEvents

so the tracks can be exercised against mocks in unit tests.
"""
from __future__ import annotations

import asyncio
import json
import math
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

import httpx

from ..hardware import MemSnapshot, capture_mem_snapshot, panic_count
from ..server import (
    LogEvents,
    footprint_gb_from_activity,
    max_pressure,
    pressure_from_activity,
)

DEFAULT_RESULTS_ROOT = Path("results")


class ServerLike(Protocol):
    model_id: str
    base_url: str

    def get_admin_stats(self) -> dict[str, Any]: ...
    def get_admin_activity(self) -> dict[str, Any]: ...
    def clear_hot_cache(self) -> dict[str, Any]: ...
    def clear_ssd_cache(self) -> dict[str, Any]: ...
    def log_offset(self) -> int: ...
    def scan_log_since(self, offset: int) -> LogEvents: ...


@dataclass
class HostProbes:
    """Injectable host probes (swap in fakes for tests)."""

    mem: Callable[[], MemSnapshot] = capture_mem_snapshot
    panics: Callable[[], int] = panic_count


def results_dir(model_id: str, root: Path | str = DEFAULT_RESULTS_ROOT) -> Path:
    p = Path(root) / model_id
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------------------
# Stats helpers
# ---------------------------------------------------------------------------


def percentile(values: list[float], p: float) -> float:
    """Linear-interpolated percentile (p in [0, 100]); 0.0 for empty input."""
    vals = sorted(v for v in values if v is not None and not math.isnan(v))
    if not vals:
        return 0.0
    if len(vals) == 1:
        return float(vals[0])
    k = (len(vals) - 1) * (p / 100.0)
    lo, hi = math.floor(k), math.ceil(k)
    if lo == hi:
        return float(vals[lo])
    return float(vals[lo] + (vals[hi] - vals[lo]) * (k - lo))


def mean(values: list[float]) -> float:
    vals = [v for v in values if v is not None]
    return float(statistics.fmean(vals)) if vals else 0.0


def estimate_tokens(text: str) -> int:
    """Cheap tokenizer-free estimate (~3.6 chars/token for code/English mix)."""
    return int(len(text) / 3.6)


# ---------------------------------------------------------------------------
# Streaming chat completions
# ---------------------------------------------------------------------------


@dataclass
class StreamResult:
    ok: bool = False
    error: str = ""
    status_code: int = 0
    ttft_s: float = 0.0
    wall_s: float = 0.0
    content: str = ""
    reasoning_content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    finish_reason: str = ""
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int | None = None
    server_ttft_s: float | None = None
    server_decode_tps: float | None = None
    server_prefill_tps: float | None = None

    @property
    def decode_tps(self) -> float | None:
        """Client-measured decode rate: completion tokens after the first one."""
        gen_s = self.wall_s - self.ttft_s
        if self.completion_tokens > 1 and gen_s > 0:
            return (self.completion_tokens - 1) / gen_s
        return self.server_decode_tps

    @property
    def prefill_tps(self) -> float | None:
        uncached = max(0, self.prompt_tokens - self.cached_tokens)
        if uncached > 0 and self.ttft_s > 0:
            return uncached / self.ttft_s
        return None

    @property
    def cached_frac(self) -> float:
        return self.cached_tokens / self.prompt_tokens if self.prompt_tokens else 0.0

    def assistant_message(self, preserve_thinking: bool = True) -> dict[str, Any]:
        """Assistant turn to append to history (reasoning round-tripped)."""
        msg: dict[str, Any] = {"role": "assistant", "content": self.content or ""}
        if preserve_thinking and self.reasoning_content:
            msg["reasoning_content"] = self.reasoning_content
        if self.tool_calls:
            msg["tool_calls"] = self.tool_calls
        return msg


def _merge_tool_call_delta(acc: dict[int, dict[str, Any]], deltas: list[dict[str, Any]]) -> None:
    for d in deltas or []:
        idx = d.get("index", len(acc))
        tc = acc.setdefault(idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
        if d.get("id"):
            tc["id"] = d["id"]
        fn = d.get("function") or {}
        if fn.get("name"):
            tc["function"]["name"] += fn["name"]
        args = fn.get("arguments")
        if args is not None:
            tc["function"]["arguments"] += args if isinstance(args, str) else json.dumps(args)


def _apply_usage(res: StreamResult, usage: dict[str, Any]) -> None:
    res.prompt_tokens = int(usage.get("prompt_tokens") or 0)
    res.completion_tokens = int(usage.get("completion_tokens") or 0)
    ptd = usage.get("prompt_tokens_details") or {}
    res.cached_tokens = int(ptd.get("cached_tokens") or 0)
    ctd = usage.get("completion_tokens_details")
    if isinstance(ctd, dict) and ctd.get("reasoning_tokens") is not None:
        res.reasoning_tokens = int(ctd["reasoning_tokens"])
    res.server_ttft_s = usage.get("time_to_first_token")
    res.server_decode_tps = usage.get("generation_tokens_per_second")
    res.server_prefill_tps = usage.get("prompt_tokens_per_second")


async def stream_chat(
    client: httpx.AsyncClient,
    payload: dict[str, Any],
    *,
    timeout_s: float = 1800.0,
    cancel_event: asyncio.Event | None = None,
) -> StreamResult:
    """POST a streaming ``/v1/chat/completions`` and measure it client-side.

    TTFT = time until the first non-empty content / reasoning / tool-call delta.
    Never raises for HTTP/transport errors; they are reported in ``error``.
    """
    body = dict(payload)
    body["stream"] = True
    body.setdefault("stream_options", {"include_usage": True})
    res = StreamResult()
    tool_acc: dict[int, dict[str, Any]] = {}
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    t0 = time.perf_counter()
    try:
        async with client.stream("POST", "/v1/chat/completions", json=body, timeout=timeout_s) as resp:
            res.status_code = resp.status_code
            if resp.status_code >= 400:
                raw = await resp.aread()
                res.error = f"HTTP {resp.status_code}: {raw[:500].decode('utf-8', 'replace')}"
                res.wall_s = time.perf_counter() - t0
                return res
            async for line in resp.aiter_lines():
                if cancel_event is not None and cancel_event.is_set():
                    res.error = "cancelled: host health watchdog"
                    break
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if chunk.get("error"):
                    res.error = str(chunk["error"])[:500]
                    break
                if chunk.get("usage"):
                    _apply_usage(res, chunk["usage"])
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    c = delta.get("content")
                    r = delta.get("reasoning_content") or delta.get("reasoning")
                    tcs = delta.get("tool_calls")
                    if (c or r or tcs) and res.ttft_s == 0.0:
                        res.ttft_s = time.perf_counter() - t0
                    if c:
                        content_parts.append(c)
                    if r:
                        reasoning_parts.append(r)
                    if tcs:
                        _merge_tool_call_delta(tool_acc, tcs)
                    if choice.get("finish_reason"):
                        res.finish_reason = choice["finish_reason"]
    except (httpx.HTTPError, OSError) as exc:
        res.error = f"{type(exc).__name__}: {exc}"[:500]
    res.wall_s = time.perf_counter() - t0
    res.content = "".join(content_parts)
    res.reasoning_content = "".join(reasoning_parts)
    res.tool_calls = [tool_acc[k] for k in sorted(tool_acc)]
    for i, tc in enumerate(res.tool_calls):
        if not tc["id"]:
            tc["id"] = f"call_{i}"
    if res.ttft_s == 0.0 and res.server_ttft_s:
        res.ttft_s = float(res.server_ttft_s)
    res.ok = not res.error and bool(res.finish_reason or res.content or res.tool_calls)
    if not res.ok and not res.error:
        res.error = "empty response"
    return res


def chat_payload(
    model_id: str,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int,
    reasoning_effort: str | None = None,
    preserve_thinking: bool | None = None,
    tools: list[dict[str, Any]] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    p: dict[str, Any] = {"model": model_id, "messages": messages, "max_tokens": max_tokens}
    if reasoning_effort:
        p["reasoning_effort"] = reasoning_effort
    if preserve_thinking is not None:
        p["chat_template_kwargs"] = {"preserve_thinking": preserve_thinking}
    if tools:
        p["tools"] = tools
    p.update(extra)
    return p


# ---------------------------------------------------------------------------
# Telemetry poller
# ---------------------------------------------------------------------------


@dataclass
class TelemetryPeaks:
    peak_wired_gb: float = 0.0
    free_gb_min: float = float("inf")
    peak_omlx_footprint_gb: float = 0.0
    pressure_level_peak: str = "normal"
    samples: int = 0

    def finalize(self) -> "TelemetryPeaks":
        if self.free_gb_min == float("inf"):
            self.free_gb_min = 0.0
        return self


class TelemetryPoller:
    """Poll vm_stat + /admin/api/activity every ``interval_s`` while active.

    Optional watchdog: when ``hard_stop_wired_gb`` is exceeded or the pressure
    level reaches ``hard``, ``tripped`` is set (and ``trip_reason`` filled) so
    in-flight requests can be aborted.
    """

    def __init__(
        self,
        server: ServerLike | None,
        probes: HostProbes | None = None,
        interval_s: float = 0.5,
        hard_stop_wired_gb: float | None = None,
    ) -> None:
        self.server = server
        self.probes = probes or HostProbes()
        self.interval_s = interval_s
        self.hard_stop_wired_gb = hard_stop_wired_gb
        self.peaks = TelemetryPeaks()
        self.tripped = asyncio.Event()
        self.trip_reason = ""
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    async def sample_once(self) -> None:
        mem: MemSnapshot | None = None
        try:
            mem = await asyncio.to_thread(self.probes.mem)
        except Exception:  # noqa: BLE001 - telemetry must never kill a run
            mem = None
        activity: dict[str, Any] = {}
        if self.server is not None:
            try:
                activity = await asyncio.to_thread(self.server.get_admin_activity)
            except Exception:  # noqa: BLE001
                activity = {}
        pk = self.peaks
        pk.samples += 1
        if mem is not None:
            pk.peak_wired_gb = max(pk.peak_wired_gb, mem.wired_gb)
            pk.free_gb_min = min(pk.free_gb_min, mem.free_gb)
        if activity:
            pk.peak_omlx_footprint_gb = max(pk.peak_omlx_footprint_gb, footprint_gb_from_activity(activity))
        pk.pressure_level_peak = max_pressure(
            pk.pressure_level_peak,
            pressure_from_activity(activity) if activity else None,
            # Kernel "critical" ≙ hard; kernel "warn" ≙ soft.
            mem.vm_pressure if mem is not None else None,
        )
        if not self.tripped.is_set():
            if self.hard_stop_wired_gb is not None and mem is not None and mem.wired_gb >= self.hard_stop_wired_gb:
                self.trip_reason = f"hard_stop_wired_gb: wired {mem.wired_gb:.2f} >= {self.hard_stop_wired_gb:.2f} GB"
                self.tripped.set()
            elif pk.pressure_level_peak == "hard":
                self.trip_reason = "pressure_level_hard"
                self.tripped.set()

    async def _run(self) -> None:
        while not self._stop.is_set():
            await self.sample_once()
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval_s)
            except asyncio.TimeoutError:
                pass

    async def __aenter__(self) -> "TelemetryPoller":
        self._stop.clear()
        self._task = asyncio.create_task(self._run())
        return self

    async def __aexit__(self, *exc: Any) -> None:
        self._stop.set()
        if self._task is not None:
            await self._task
        await self.sample_once()  # final post-run sample
        self.peaks.finalize()
