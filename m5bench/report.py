"""M5-Bench reporting: Model Cards, Leaderboard, charts and a self-contained HTML report.

Input layout (produced by the Track A/B/C runners)::

    models/<model_id>.toml                 # ModelSpec (TEMPLATE.toml is ignored)
    results/<model_id>/concurrency.json    # Track A: list[ConcurrencyPoint]
    results/<model_id>/context.json        # Track B: list[ContextPoint]
    results/<model_id>/agentic.json        # Track C: list[AgenticTrialResult]
    results/<model_id>/hardware.json       # optional per-model hardware snapshot
    results/hardware.json | results/hardware/*.json   # latest global snapshot

Every track is optional. A model with only Track A/B still yields a valid card;
quality metrics are rendered as "n/a" until Track C results exist.

Outputs::

    results/cards/<model_id>.md / .json
    results/LEADERBOARD.md
    results/REPORT.html
    results/charts/{pareto_quality_vs_memory,concurrency_cache_purge,
                    context_health_envelope,agentic_failure_taxonomy}.{png,svg}

Public entry point: :func:`generate_all_reports`.
"""
from __future__ import annotations

import base64
import dataclasses
import html
import json
import logging
import math
import random
import re
import statistics
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from m5bench.schema import (
    AgenticTrialResult,
    ConcurrencyPoint,
    ContextPoint,
    EnvelopePoint,
    ModelCard,
    ModelSpec,
    TurnTelemetry,
    write_json,
)
from m5bench.tracks.fidelity import compute_kl_vs_reference

log = logging.getLogger(__name__)

# --------------------------------------------------------------------------------------
# Constants & thresholds (documented in docs/METHODOLOGY.md)
# --------------------------------------------------------------------------------------

GIB_TO_GB = 1024**3 / 1e9
METAL_WIRED_CAP_GIB = 50.0
METAL_WIRED_CAP_GB = METAL_WIRED_CAP_GIB  # hardware.py reports GiB in *_gb fields (51200 MiB = 50.0 GiB)
HEALTHY_WIRED_GB = 47.5
SWAP_NOISE_PER_STEP_MB = 8.0
SWAP_HARD_LIMIT_MB = 512.0
SWAP_PRESSURE_WIRED_GB = 45.0
REFERENCE_CTX_TOKENS = 65_536  # "64K" reference depth for cold TTFT / prefill
REFERENCE_CTX_TOLERANCE = 0.10
UNHEALTHY_PRESSURE = {"critical", "urgent", "warn_critical", "hard"}
FAILURE_CLASSES = ("execution", "coherence", "verification", "infrastructure")
TAXONOMY_KEYS = ("none",) + FAILURE_CLASSES

CHART_NAMES = (
    "pareto_quality_vs_memory",
    "concurrency_cache_purge",
    "context_health_envelope",
    "agentic_failure_taxonomy",
    "quant_fidelity_and_reliability",
)
ENVELOPE_CHART_NAME = "joint_subagent_context_envelope"

_NON_MODEL_RESULT_DIRS = {"cards", "charts", "raw", "hardware"}
_TRACK_FILES = {
    "A": "concurrency.json",
    "B": "context.json",
    "C": "agentic.json",
    "Q": "fidelity.json",
    "D": "envelope.json",
}
_LIST_KEYS = ("points", "results", "trials", "steps", "data", "items")

NA = "n/a"


# --------------------------------------------------------------------------------------
# Small numeric helpers (None/NaN-safe, never divide by zero)
# --------------------------------------------------------------------------------------


def _num(x: Any) -> float | None:
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else v


def _clean(xs: Iterable[Any]) -> list[float]:
    return [v for v in (_num(x) for x in xs) if v is not None]


def _median(xs: Iterable[Any]) -> float | None:
    vals = _clean(xs)
    return statistics.median(vals) if vals else None


def _mean(xs: Iterable[Any]) -> float | None:
    vals = _clean(xs)
    return statistics.fmean(vals) if vals else None


def _max(xs: Iterable[Any]) -> float | None:
    vals = _clean(xs)
    return max(vals) if vals else None


def _safe_div(a: float, b: float, default: float = 0.0) -> float:
    return a / b if b else default


def _first(*vals: Any) -> Any:
    for v in vals:
        if v is not None:
            return v
    return None


def _ratio_to_pct(x: float | None) -> float | None:
    """Normalise a retention value that may be a ratio (0.83) or a percentage (83.0)."""
    if x is None:
        return None
    return x * 100.0 if x <= 2.0 else x


def _size_label(s: str) -> str:
    return str(s).strip().upper().replace(" ", "")


def _ctx_label(tokens: int) -> str:
    if tokens >= 1024 * 1024 and tokens % (1024 * 1024) == 0:
        return f"{tokens // (1024 * 1024)}M"
    if tokens >= 1024:
        return f"{round(tokens / 1024)}K"
    return str(tokens)


# --------------------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------------------


def _default_for(annotation: str) -> Any:
    a = str(annotation)
    if "None" in a:
        return None
    if a.startswith("list"):
        return []
    if a.startswith("dict"):
        return {}
    if a == "bool":
        return False
    if a == "int":
        return 0
    if a == "float":
        return 0.0
    return ""


def _coerce(cls: type, raw: dict[str, Any]) -> Any:
    """Build dataclass ``cls`` from a dict, ignoring unknown keys and defaulting missing ones."""
    kwargs: dict[str, Any] = {}
    for f in dataclasses.fields(cls):
        if f.name in raw:
            kwargs[f.name] = raw[f.name]
        elif f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
            continue
        else:
            kwargs[f.name] = _default_for(f.type)
    return cls(**kwargs)


def _records(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("Skipping unreadable results file %s: %s", path, exc)
        return []
    if isinstance(data, dict):
        for key in _LIST_KEYS:
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            data = [data]
    if not isinstance(data, list):
        return []
    return [r for r in data if isinstance(r, dict)]


def load_concurrency(path: Path) -> list[ConcurrencyPoint]:
    return [_coerce(ConcurrencyPoint, r) for r in _records(path)]


def load_context(path: Path) -> list[ContextPoint]:
    return [_coerce(ContextPoint, r) for r in _records(path)]


def load_envelope(path: Path) -> list[EnvelopePoint]:
    return [_coerce(EnvelopePoint, r) for r in _records(path)]


def load_agentic(path: Path) -> list[AgenticTrialResult]:
    trials = []
    for r in _records(path):
        t = _coerce(AgenticTrialResult, r)
        t.turns = [_coerce(TurnTelemetry, x) for x in (t.turns or []) if isinstance(x, dict)]
        trials.append(t)
    return trials


def _read_dict(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def find_latest_hardware(results_dir: Path) -> dict[str, Any] | None:
    """Return the most recent global hardware snapshot, if any."""
    candidates: list[Path] = []
    single = results_dir / "hardware.json"
    if single.is_file():
        candidates.append(single)
    hw_dir = results_dir / "hardware"
    if hw_dir.is_dir():
        candidates.extend(p for p in hw_dir.glob("*.json") if p.is_file())
    for p in sorted(candidates, key=lambda p: (p.stat().st_mtime, p.name), reverse=True):
        data = _read_dict(p)
        if data is not None:
            return data
    return None


def _load_raw_toml(path: Path) -> dict[str, Any]:
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    m = data.get("model", data)
    return m if isinstance(m, dict) else {}


def discover_specs(models_dir: Path) -> dict[str, tuple[ModelSpec, dict[str, Any]]]:
    specs: dict[str, tuple[ModelSpec, dict[str, Any]]] = {}
    if not models_dir.is_dir():
        return specs
    for p in sorted(models_dir.glob("*.toml")):
        if p.stem.upper() == "TEMPLATE":
            continue
        try:
            spec = ModelSpec.from_toml(p)
        except Exception as exc:  # malformed toml or missing required keys
            log.warning("Skipping invalid model spec %s: %s", p, exc)
            continue
        specs[spec.id] = (spec, _load_raw_toml(p))
    return specs


# --------------------------------------------------------------------------------------
# Aggregation
# --------------------------------------------------------------------------------------


def _effective_wired_limits(hardware: dict[str, Any] | None) -> tuple[float, float]:
    """Return ``(metal_cap_gib, healthy_wired_gb)`` from hardware metadata, defaulting to ``(50.0, 47.5)``."""
    if not hardware:
        return METAL_WIRED_CAP_GIB, HEALTHY_WIRED_GB
    mb = _num(hardware.get("iogpu_wired_limit_mb"))
    if mb is not None and mb > 0:
        cap = round(mb / 1024.0, 2)
        healthy = round(cap - 3.0, 2) if cap >= 51.5 else HEALTHY_WIRED_GB
        return cap, healthy
    cap_gb = _num(hardware.get("metal_wired_cap_gb") or hardware.get("metal_wired_limit_gb"))
    if cap_gb is not None and cap_gb > 0:
        cap = round(cap_gb, 2)
        healthy = round(cap - 3.0, 2) if cap >= 51.5 else HEALTHY_WIRED_GB
        return cap, healthy
    return METAL_WIRED_CAP_GIB, HEALTHY_WIRED_GB


def _bundles_wired_limits(bundles: Sequence[ModelBundle]) -> tuple[float, float]:
    if not bundles:
        return METAL_WIRED_CAP_GIB, HEALTHY_WIRED_GB
    limits = [b.wired_limits for b in bundles]
    return max(limits, key=lambda pair: (pair[0], pair[1]))


def _env_point_healthy(p: EnvelopePoint) -> bool:
    return (
        bool(p.all_ok)
        and not p.stopped_reason
        and str(p.zone or "") not in ("unsafe", "rejected")
        and (p.panics_delta or 0) == 0
    )


def _env_active_points(points: Sequence[EnvelopePoint]) -> list[EnvelopePoint]:
    """Non-boundary-stop Track D cells when any exist, else all cells (so all-failing Track D is caught)."""
    healthy = [p for p in points if _env_point_healthy(p)]
    return healthy if healthy else list(points)


@dataclass
class ModelBundle:
    """Card plus the raw per-track data needed for charts and the leaderboard."""

    spec: ModelSpec
    card: ModelCard
    concurrency: list[ConcurrencyPoint] = field(default_factory=list)
    context: list[ContextPoint] = field(default_factory=list)
    agentic: list[AgenticTrialResult] = field(default_factory=list)
    fidelity: dict[str, Any] | None = None
    envelope: list[EnvelopePoint] = field(default_factory=list)
    median_solve_wall_s: float | None = None
    max_healthy_ctx_point: ContextPoint | None = None

    @property
    def wired_limits(self) -> tuple[float, float]:
        return _effective_wired_limits(self.card.hardware)

    @property
    def tracks(self) -> list[str]:
        out = []
        if self.concurrency:
            out.append("A")
        if self.context:
            out.append("B")
        if self.agentic:
            out.append("C")
        if self.fidelity:
            out.append("Q")
        if self.envelope:
            out.append("D")
        return out

    @property
    def has_quality(self) -> bool:
        return bool(self.agentic)

    @property
    def swap_healthy(self) -> bool:
        def _violates(swap_mb: float, peak_wired_gb: float, pressures: Iterable[str]) -> bool:
            if swap_mb <= SWAP_NOISE_PER_STEP_MB:
                return False
            if swap_mb > SWAP_HARD_LIMIT_MB:
                return True
            if peak_wired_gb <= 0.0 or peak_wired_gb >= SWAP_PRESSURE_WIRED_GB:
                return True
            return any(str(p or "").lower() not in ("normal", "ok", "") for p in pressures)

        if self.fidelity:
            if _violates(
                _num(self.fidelity.get("swap_delta_mb")) or 0.0,
                _num(self.fidelity.get("peak_wired_gb")) or 0.0,
                (str(self.fidelity.get("vm_pressure_after") or ""), str(self.fidelity.get("pressure_level_peak") or "")),
            ):
                return False
        for t in self.agentic:
            vr = t.verifier_report if isinstance(t.verifier_report, dict) else {}
            if _violates(
                _num(t.swap_delta_mb) or 0.0,
                _num(t.peak_wired_gb) or 0.0,
                (str(vr.get("vm_pressure_after") or ""), str(vr.get("pressure_level_peak") or "")),
            ):
                return False
        for p in self.concurrency:
            if _violates(
                _num(p.swap_delta_mb) or 0.0,
                _num(p.peak_wired_gb) or 0.0,
                (str(p.pressure_level_peak or ""),),
            ):
                return False
        for p in self.context:
            if _violates(
                _num(p.swap_delta_mb) or 0.0,
                _num(p.peak_wired_gb) or 0.0,
                (str(p.pressure_level or ""),),
            ):
                return False
        for p in _env_active_points(self.envelope):
            if _violates(
                _num(p.swap_delta_mb) or 0.0,
                _num(p.peak_wired_gb) or 0.0,
                (str(p.pressure_level_peak or ""),),
            ):
                return False
        return True

    @property
    def healthy(self) -> bool:
        c = self.card
        _, healthy_wired_gb = self.wired_limits
        if (not self.swap_healthy) or c.panics_total != 0 or c.peak_wired_gb <= 0:
            return False
        if self.fidelity:
            if (int(self.fidelity.get("panics_delta") or 0) != 0
                    or (_num(self.fidelity.get("peak_wired_gb")) or 0.0) > healthy_wired_gb):
                return False
        if self.context and c.max_healthy_ctx_tokens <= 0:
            return False
        if self.envelope and not any(_env_point_healthy(p) for p in self.envelope):
            return False
        if any((_num(t.peak_wired_gb) or 0.0) > healthy_wired_gb for t in self.agentic):
            return False
        if self.concurrency and not any((_num(p.peak_wired_gb) or 0.0) <= healthy_wired_gb and _point_is_clean(p) for p in self.concurrency):
            return False
        # Ignore intentional boundary-probe stops (ok=False & stopped_reason with 0 swap/panics)
        non_stop_wired = (
            [_num(p.peak_wired_gb) or 0.0 for p in self.concurrency if p.all_ok]
            + [_num(p.peak_wired_gb) or 0.0 for p in self.context if p.ok or not p.stopped_reason]
            + [_num(t.peak_wired_gb) or 0.0 for t in self.agentic]
            + [_num(p.peak_wired_gb) or 0.0 for p in self.envelope if _env_point_healthy(p)]
        )
        return bool(non_stop_wired) and max(non_stop_wired) <= healthy_wired_gb


def _point_is_clean(p: ConcurrencyPoint) -> bool:
    return (
        bool(p.all_ok)
        and (p.hot_cache_evictions or 0) == 0
        and (_num(p.swap_delta_mb) or 0.0) <= 0
        and (p.panics_delta or 0) == 0
        and str(p.pressure_level_peak or "").lower() in ("normal", "ok", "")
    )


def max_subagents_no_purge(points: Sequence[ConcurrencyPoint], hot_cache_size: str | None = None) -> int | None:
    """Largest N such that every measured N' <= N completed with zero hot-cache evictions,
    zero swap growth and zero panics. Returns ``None`` when no points match ``hot_cache_size``."""
    sel = [p for p in points if hot_cache_size is None or _size_label(p.hot_cache_max_size) == _size_label(hot_cache_size)]
    if not sel:
        return None
    by_n: dict[int, bool] = {}
    for p in sel:
        by_n[int(p.n_concurrent)] = by_n.get(int(p.n_concurrent), True) and _point_is_clean(p)
    best = 0
    for n in sorted(by_n):
        if not by_n[n]:
            break
        best = n
    return best


def _ctx_point_healthy(p: ContextPoint, healthy_wired_gb: float = HEALTHY_WIRED_GB) -> bool:
    return (
        bool(p.ok)
        and (_num(p.peak_wired_gb) or 0.0) <= healthy_wired_gb
        and (_num(p.swap_delta_mb) or 0.0) <= 0
        and (p.panics_delta or 0) == 0
        and str(p.pressure_level or "").lower() not in UNHEALTHY_PRESSURE
    )


def max_healthy_context(points: Sequence[ContextPoint], healthy_wired_gb: float = HEALTHY_WIRED_GB) -> ContextPoint | None:
    """Deepest step reached before the first unhealthy step (monotone envelope)."""
    best = None
    for p in sorted(points, key=lambda p: p.target_tokens):
        if not _ctx_point_healthy(p, healthy_wired_gb=healthy_wired_gb):
            break
        best = p
    return best


def _reference_ctx_point(points: Sequence[ContextPoint]) -> ContextPoint | None:
    ok = [p for p in points if p.ok and p.target_tokens]
    if not ok:
        return None
    best = min(ok, key=lambda p: abs(p.target_tokens - REFERENCE_CTX_TOKENS))
    if abs(best.target_tokens - REFERENCE_CTX_TOKENS) > REFERENCE_CTX_TOLERANCE * REFERENCE_CTX_TOKENS:
        return None
    return best


def _resident_weights_gb(spec: ModelSpec, raw: dict[str, Any], conc: list[ConcurrencyPoint], ctx: list[ContextPoint]) -> float:
    explicit = _num(raw.get("resident_weights_gb"))
    if explicit is not None:
        return explicit
    m = re.search(r"([\d.]+)\s*GB\s+(?:wired\s+)?resident", spec.notes or "", re.IGNORECASE)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            pass
    # Lower bound: smallest observed wired footprint (single agent / shallow context).
    observed = _clean([p.peak_wired_gb for p in conc if p.n_concurrent <= 1] + [p.peak_wired_gb for p in ctx])
    return min(observed) if observed else 0.0


def _per_task_pass(trials: Sequence[AgenticTrialResult]) -> dict[str, float]:
    by_task: dict[str, list[bool]] = {}
    for t in trials:
        by_task.setdefault(t.task_id, []).append(bool(t.passed))
    return {k: _safe_div(sum(v), len(v)) for k, v in by_task.items()}


def _multi_trial_stats(
    trials: Sequence[AgenticTrialResult],
) -> tuple[float | None, float | None, int | None, float | None, float | None]:
    if not trials:
        return None, None, None, None, None
    by_task: dict[str, list[bool]] = {}
    for t in trials:
        by_task.setdefault(t.task_id, []).append(bool(t.passed))
    task_rates = [sum(v) / len(v) for v in by_task.values()]
    n_tasks = len(task_rates)
    counts = [len(v) for v in by_task.values()]
    trials_per_task = max(counts) if counts else 0
    pass_pow_k = round(sum(1 for v in by_task.values() if all(v)) / n_tasks, 4) if n_tasks else None
    pass_at_k = round(sum(1 for v in by_task.values() if any(v)) / n_tasks, 4) if n_tasks else None
    rng = random.Random(42)
    boot = sorted(
        sum(rng.choice(task_rates) for _ in range(n_tasks)) / n_tasks
        for _ in range(2000)
    )
    ci_low = round(boot[int(0.025 * len(boot))], 4)
    ci_high = round(boot[int(0.975 * len(boot))], 4)
    return pass_pow_k, pass_at_k, trials_per_task, ci_low, ci_high


def _schema_violation_rate(trials: Sequence[AgenticTrialResult]) -> float:
    """Schema errors per tool-call attempt (falls back to per turn when no turn telemetry)."""
    errors = sum(int(t.schema_error_count or 0) for t in trials)
    calls = 0
    for t in trials:
        if t.turns:
            calls += sum(int(x.tool_calls_count or 0) + int(x.schema_errors or 0) for x in t.turns)
        else:
            calls += int(t.turns_used or 0)
    return min(1.0, _safe_div(errors, calls)) if errors else 0.0


def _verdict(b: ModelBundle) -> str:
    c = b.card
    _, healthy_wired_gb = b.wired_limits
    parts: list[str] = []
    if c.panics_total > 0:
        parts.append(f"UNSAFE: {c.panics_total} kernel panic(s) observed")
    if not b.swap_healthy:
        parts.append(f"swap grew by {c.swap_mb_total:.0f} MB (violates zero-swap invariant)")
    if c.peak_wired_gb > healthy_wired_gb:
        parts.append(f"peak wired {c.peak_wired_gb:.1f} GB exceeds {healthy_wired_gb} GB healthy threshold")
    health = "HEALTHY" if not parts else "; ".join(parts)
    if not b.has_quality:
        missing = ", ".join(f"Track {t}" for t in "ABC" if t not in b.tracks)
        return f"PARTIAL ({health}) - quality pending; missing {missing}."
    tier = "Strong" if c.pass_at_1 >= 0.7 else "Capable" if c.pass_at_1 >= 0.5 else "Limited" if c.pass_at_1 >= 0.3 else "Weak"
    env = f"{c.max_subagents_no_purge} purge-free subagents, healthy to {c.healthy_ctx_label or NA} context"
    return f"{tier} ({c.pass_at_1 * 100:.1f}% Pass@1) | {health} | {env}."


def build_bundle(
    spec: ModelSpec,
    raw_spec: dict[str, Any],
    conc: list[ConcurrencyPoint],
    ctx: list[ContextPoint],
    agentic: list[AgenticTrialResult],
    hardware: dict[str, Any],
    fidelity: dict[str, Any] | None = None,
    envelope: list[EnvelopePoint] | None = None,
) -> ModelBundle:
    envelope_pts = list(envelope or [])
    hot_default = spec.hot_cache_max_size
    conc_default = [p for p in conc if _size_label(p.hot_cache_max_size) == _size_label(hot_default)] or conc
    n1 = sorted(conc_default, key=lambda p: p.n_concurrent)[:1]

    _, healthy_wired_gb = _effective_wired_limits(hardware)
    ctx_best = max_healthy_context(ctx, healthy_wired_gb=healthy_wired_gb)
    ref = _reference_ctx_point(ctx)

    # ---- Track C quality ----
    per_task = _per_task_pass(agentic)
    n_trials = len(agentic)
    passed = [t for t in agentic if t.passed]
    pass_at_1 = _safe_div(sum(per_task.values()), len(per_task))
    tasks_passed = sum(1 for v in per_task.values() if v >= 0.5)
    rev = [t.reverse_test_pass for t in agentic if t.reverse_test_pass is not None]
    total_wall_h = sum(_clean(t.wall_s for t in agentic)) / 3600.0
    taxonomy = {k: 0 for k in TAXONOMY_KEYS}
    for t in agentic:
        fc = str(t.failure_class or "none")
        if t.passed and fc != "none":
            fc = "none"
        if not t.passed and fc == "none":
            fc = "verification"  # failed without a classified cause → verifier said no
        taxonomy[fc] = taxonomy.get(fc, 0) + 1

    prompt_tok = sum(int(t.total_prompt_tokens or 0) for t in agentic)
    cached_tok = sum(int(t.total_cached_tokens or 0) for t in agentic)

    warm_ttft = _first(
        _median(t.ttft_p50_s for t in agentic),
        _num(n1[0].turn2_ttft_p50_s) if n1 else None,
        _median(p.warm_ttft_s for p in ctx),
        0.0,
    )
    decode = _first(
        _median(t.decode_tps_median for t in agentic),
        _num(n1[0].per_agent_decode_tps_mean) if n1 else None,
        _median(p.warm_decode_tps for p in ctx),
        0.0,
    )
    if prompt_tok:
        kv_hit = 100.0 * cached_tok / prompt_tok
    else:
        kv_hit = 100.0 * (_first(_mean(p.turn2_cached_frac_mean for p in conc_default), _mean(p.warm_cached_frac for p in ctx), 0.0))

    env_active = _env_active_points(envelope_pts)
    peak_wired = _max(
        [p.peak_wired_gb for p in conc]
        + [p.peak_wired_gb for p in ctx if p.ok or not p.stopped_reason]
        + [t.peak_wired_gb for t in agentic]
        + [p.peak_wired_gb for p in envelope_pts if _env_point_healthy(p)]
        + ([fidelity.get("peak_wired_gb")] if fidelity else [])
    ) or 0.0
    swap = sum(
        max(0.0, v)
        for v in _clean(
            [p.swap_delta_mb for p in conc]
            + [p.swap_delta_mb for p in ctx]
            + [t.swap_delta_mb for t in agentic]
            + [p.swap_delta_mb for p in env_active]
            + ([fidelity.get("swap_delta_mb")] if fidelity else [])
        )
    )
    panics = sum(
        int(x or 0)
        for x in (
            [p.panics_delta for p in conc]
            + [p.panics_delta for p in ctx]
            + [t.panics_delta for t in agentic]
            + [p.panics_delta for p in envelope_pts]
            + ([fidelity.get("panics_delta")] if fidelity else [])
        )
    )

    pass_pow_k, pass_at_k, trials_per_task, ci_low, ci_high = _multi_trial_stats(agentic)
    fidelity_exact = _num(fidelity.get("exact_match_rate")) if fidelity else None

    retention = None
    if ctx_best is not None:
        retention = _ratio_to_pct(_num(ctx_best.decode_retention_vs_64k))

    card = ModelCard(
        model_id=spec.id,
        repo_id=spec.repo_id,
        quant=spec.quant,
        bits_per_weight=float(spec.bits_per_weight),
        architecture=spec.architecture,
        engine=spec.engine,
        hardware=dict(hardware),
        resident_weights_gb=round(_resident_weights_gb(spec, raw_spec, conc, ctx), 2),
        max_subagents_no_purge=_first(max_subagents_no_purge(conc, hot_default), max_subagents_no_purge(conc), 0),
        max_subagents_no_purge_8gb=max_subagents_no_purge(conc, "8GB"),
        max_healthy_ctx_tokens=int(ctx_best.target_tokens) if ctx_best else 0,
        healthy_ctx_label=(ctx_best.label or _ctx_label(ctx_best.target_tokens)) if ctx_best else "",
        pass_at_1=round(pass_at_1, 4),
        tasks_passed=tasks_passed,
        tasks_total=len(per_task),
        blocker_pass_rate=round(_safe_div(sum(1 for t in agentic if t.blockers_passed), n_trials), 4),
        reverse_test_pass_rate=round(_safe_div(sum(1 for r in rev if r), len(rev)), 4) if rev else None,
        first_try_pass_rate=round(_safe_div(sum(1 for t in agentic if t.first_try_pass), n_trials), 4),
        schema_violation_rate=round(_schema_violation_rate(agentic), 4),
        cold_ttft_64k_s=_num(ref.cold_ttft_s) if ref else None,
        warm_ttft_p50_s=round(float(warm_ttft), 4),
        prefill_64k_tps=_num(ref.cold_prefill_tps) if ref else None,
        decode_tps_median=round(float(decode), 2),
        kv_prefix_cache_hit_pct=round(float(kv_hit), 2),
        decode_retention_max_ctx_pct=round(retention, 2) if retention is not None else None,
        peak_wired_gb=round(float(peak_wired), 2),
        swap_mb_total=round(float(swap), 2),
        panics_total=int(panics),
        median_tokens_to_solution=float(_median(t.total_completion_tokens for t in passed) or 0.0),
        solved_tasks_per_hour=round(_safe_div(len(passed), total_wall_h), 3),
        quality_per_gb=round(_safe_div(pass_at_1 * 100.0, float(peak_wired)), 4),
        failure_taxonomy=taxonomy,
        pass_pow_k=pass_pow_k,
        pass_at_k=pass_at_k,
        trials_per_task=trials_per_task,
        pass_at_1_ci_low=ci_low,
        pass_at_1_ci_high=ci_high,
        fidelity_exact_rate=fidelity_exact,
    )
    bundle = ModelBundle(
        spec=spec,
        card=card,
        concurrency=conc,
        context=ctx,
        agentic=agentic,
        fidelity=fidelity,
        envelope=envelope_pts,
        median_solve_wall_s=_median(t.wall_s for t in passed),
        max_healthy_ctx_point=ctx_best,
    )
    card.verdict = _verdict(bundle)
    return bundle


def collect_bundles(models_dir: Path, results_dir: Path, hardware: dict[str, Any] | None = None) -> list[ModelBundle]:
    specs = discover_specs(models_dir)
    global_hw = hardware if hardware is not None else find_latest_hardware(results_dir)

    model_ids = set(specs)
    if results_dir.is_dir():
        for d in results_dir.iterdir():
            if d.is_dir() and d.name not in _NON_MODEL_RESULT_DIRS and any((d / f).is_file() for f in _TRACK_FILES.values()):
                model_ids.add(d.name)

    bundles: list[ModelBundle] = []
    for mid in sorted(model_ids):
        mdir = results_dir / mid
        conc = load_concurrency(mdir / _TRACK_FILES["A"])
        ctx = load_context(mdir / _TRACK_FILES["B"])
        agentic = load_agentic(mdir / _TRACK_FILES["C"])
        fidelity = _read_dict(mdir / _TRACK_FILES["Q"])
        envelope = load_envelope(mdir / _TRACK_FILES["D"])
        if not (conc or ctx or agentic or fidelity or envelope):
            continue  # spec exists but nothing measured yet
        if mid in specs:
            spec, raw = specs[mid]
        else:
            log.warning("No models/%s.toml found; using placeholder spec for card.", mid)
            spec, raw = ModelSpec(id=mid, repo_id="unknown", model_path=""), {}
        hw = hardware if hardware is not None else (_read_dict(mdir / "hardware.json") or global_hw or {})
        bundles.append(build_bundle(spec, raw, conc, ctx, agentic, hw, fidelity=fidelity, envelope=envelope))

    # Populate Track Q cross-quant KL & Top-1 agreement against highest-bit reference (preferring oQ8e)
    with_fid = [b for b in bundles if b.fidelity]
    if with_fid:
        ref_bundle = next((b for b in with_fid if b.card.model_id == "qwen4-35b-a3b-oq8e"), None)
        if ref_bundle is None:
            ref_bundle = max(with_fid, key=lambda b: (b.card.bits_per_weight, b.card.model_id))
        for b in with_fid:
            kl = compute_kl_vs_reference(
                (ref_bundle.fidelity or {}).get("prompts", []),
                (b.fidelity or {}).get("prompts", []),
            )
            b.card.kl_vs_ref = kl.get("kl_vs_ref")
            b.card.top1_agreement_vs_ref = kl.get("top1_agreement")
            b.card.mean_nll = kl.get("mean_nll")
    return bundles


def leaderboard_order(bundles: Sequence[ModelBundle]) -> list[ModelBundle]:
    """Pass@1 desc, then warm TTFT asc, decode tok/s desc, peak wired asc.
    Models without Track C sort after those with quality results."""

    def key(b: ModelBundle) -> tuple:
        c = b.card
        ttft = c.warm_ttft_p50_s if c.warm_ttft_p50_s > 0 else math.inf
        wired = c.peak_wired_gb if c.peak_wired_gb > 0 else math.inf
        return (not b.has_quality, -c.pass_at_1, ttft, -c.decode_tps_median, wired, c.model_id)

    return sorted(bundles, key=key)


# --------------------------------------------------------------------------------------
# Table model (rendered to both Markdown and HTML)
# --------------------------------------------------------------------------------------


@dataclass
class Table:
    title: str
    headers: list[str]
    rows: list[list[str]]
    note: str = ""


def _f(x: Any, fmt: str = "{:.2f}", suffix: str = "") -> str:
    v = _num(x)
    return NA if v is None else fmt.format(v) + suffix


def _pct(x: Any, digits: int = 1) -> str:
    v = _num(x)
    return NA if v is None else f"{v * 100:.{digits}f}%"


def _md_escape(s: str) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def table_to_md(t: Table, level: int = 2) -> str:
    lines = [f"{'#' * level} {t.title}", ""]
    if t.note:
        lines += [t.note, ""]
    if not t.rows:
        lines += ["_No data recorded for this section yet._", ""]
        return "\n".join(lines)
    lines.append("| " + " | ".join(_md_escape(h) for h in t.headers) + " |")
    lines.append("|" + "|".join("---" for _ in t.headers) + "|")
    for r in t.rows:
        lines.append("| " + " | ".join(_md_escape(c) for c in r) + " |")
    lines.append("")
    return "\n".join(lines)


def table_to_html(t: Table, level: int = 3) -> str:
    out = [f"<h{level}>{html.escape(t.title)}</h{level}>"]
    if t.note:
        out.append(f"<p class='note'>{html.escape(t.note)}</p>")
    if not t.rows:
        out.append("<p class='empty'>No data recorded for this section yet.</p>")
        return "\n".join(out)
    out.append("<div class='tw'><table><thead><tr>")
    out.extend(f"<th>{html.escape(h)}</th>" for h in t.headers)
    out.append("</tr></thead><tbody>")
    for r in t.rows:
        out.append("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>")
    out.append("</tbody></table></div>")
    return "\n".join(out)


def _hardware_str(hw: dict[str, Any]) -> str:
    if not hw:
        return "unknown (no hardware snapshot)"
    keys = ("chip", "model", "cpu", "memory_gb", "unified_memory_gb", "gpu_cores", "macos", "os_version", "omlx_version")
    parts = [f"{k}={hw[k]}" for k in keys if k in hw]
    if not parts:
        parts = [f"{k}={v}" for k, v in list(hw.items())[:6] if not isinstance(v, (dict, list))]
    return ", ".join(parts) or "unknown"


def card_tables(b: ModelBundle) -> list[Table]:
    c, s = b.card, b.spec
    q = b.has_quality
    tables: list[Table] = []

    tables.append(
        Table(
            "Provenance",
            ["Field", "Value"],
            [
                ["Model ID", c.model_id],
                ["Repository", c.repo_id],
                ["Architecture", c.architecture],
                ["Quantization", f"{c.quant} ({c.bits_per_weight:.3f} bpw; backbone {s.backbone_bpw:.3f} bpw)"],
                ["Engine", c.engine],
                ["Resident weights", _f(c.resident_weights_gb, suffix=" GB")],
                ["Runtime flags", f"MTP={'on' if s.mtp_enabled else 'off'} (depth {s.mtp_fixed_depth if s.mtp_fixed_depth is not None else 'auto'}), "
                 f"PLE-SSD={'on' if s.qwen4_ple_ssd_offload else 'off'}, A8 prefill={'on' if s.a8_prefill_enabled else 'off'}, "
                 f"TurboQuant KV={'on' if s.turboquant_kv_enabled else 'off'}"],
                ["Sampling", f"T={s.temperature}, top_p={s.top_p}, top_k={s.top_k}, min_p={s.min_p}, effort={s.reasoning_effort}"],
                ["Cache config", f"hot={s.hot_cache_max_size} (write-through={s.hot_cache_write_through}), SSD={s.paged_ssd_cache_max_size}, guard={s.memory_guard_gb} GB"],
                ["Hardware", _hardware_str(c.hardware)],
                ["Tracks present", ", ".join(b.tracks) or "none"],
            ],
        )
    )

    conc_rows = []
    for p in sorted(b.concurrency, key=lambda p: (_size_label(p.hot_cache_max_size), p.n_concurrent)):
        conc_rows.append([
            str(p.n_concurrent), p.hot_cache_max_size, f"{p.ok_count}/{p.n_concurrent}",
            str(p.hot_cache_evictions), str(p.ssd_loads), _f(p.turn2_cached_frac_mean, "{:.1%}") if _num(p.turn2_cached_frac_mean) is not None else NA,
            _f(p.turn2_ttft_p50_s, suffix=" s"), _f(p.turn2_ttft_p95_s, suffix=" s"), _f(p.aggregate_decode_tps, "{:.1f}"),
            "yes" if p.mtp_parked else "no", str(p.pressure_level_peak), _f(p.peak_wired_gb, "{:.1f}"), _f(p.swap_delta_mb, "{:.0f}"),
        ])
    eight = c.max_subagents_no_purge_8gb
    tables.append(
        Table(
            "Concurrency & Cache-Purge Envelope (Track A)",
            ["N", "Hot cache", "OK", "Hot evictions", "SSD loads", "Turn-2 cached", "Turn-2 TTFT p50", "Turn-2 TTFT p95",
             "Agg decode tok/s", "MTP parked", "Pressure", "Peak wired GB", "Swap MB"],
            conc_rows,
            note=(f"**Max subagents without hot-cache purge:** {c.max_subagents_no_purge} @ {s.hot_cache_max_size}"
                  + (f"; {eight} @ 8GB" if eight is not None else "")) if conc_rows else "",
        )
    )

    cap_gb, healthy_wired_gb = b.wired_limits
    ctx_rows = []
    for p in sorted(b.context, key=lambda p: p.target_tokens):
        ctx_rows.append([
            p.label or _ctx_label(p.target_tokens), str(p.actual_prompt_tokens), "yes" if _ctx_point_healthy(p, healthy_wired_gb) else "no",
            f"{p.recall_hits}/{p.recall_total}", _f(p.cold_ttft_s, suffix=" s"), _f(p.cold_prefill_tps, "{:.0f}"),
            _f(p.warm_ttft_s, suffix=" s"), _f(p.warm_decode_tps, "{:.1f}"),
            _f(_ratio_to_pct(_num(p.decode_retention_vs_64k)), "{:.1f}", "%"),
            _f(p.peak_wired_gb, "{:.1f}"), _f(p.free_gb_min, "{:.1f}"), _f(p.swap_delta_mb, "{:.0f}"), str(p.pressure_level),
        ])
    tables.append(
        Table(
            "Context Health Envelope (Track B)",
            ["Depth", "Prompt tokens", "Healthy", "Recall", "Cold TTFT", "Cold prefill tok/s", "Warm TTFT", "Warm decode tok/s",
             "Decode retention vs 64K", "Peak wired GB", "Min free GB", "Swap MB", "Pressure"],
            ctx_rows,
            note=(f"**Max healthy context:** {c.healthy_ctx_label or NA} ({c.max_healthy_ctx_tokens:,} tokens; "
                  f"healthy = ok, peak wired <= {healthy_wired_gb} GB, 0 swap, 0 panics)") if ctx_rows else "",
        )
    )

    track_c_rows = [
        ["Pass@1", _pct(c.pass_at_1)],
        ["Tasks passed", f"{c.tasks_passed}/{c.tasks_total}"],
        ["Blocker pass rate", _pct(c.blocker_pass_rate)],
        ["Reverse-test pass rate", _pct(c.reverse_test_pass_rate)],
        ["First-try pass rate", _pct(c.first_try_pass_rate)],
        ["Schema violation rate", _pct(c.schema_violation_rate, 2)],
        ["Median tokens to solution", _f(c.median_tokens_to_solution, "{:,.0f}") if c.tasks_passed else NA],
    ] if q else []
    if q and (c.trials_per_task or 0) > 1:
        k = c.trials_per_task
        ci_txt = f"[{_pct(c.pass_at_1_ci_low)}, {_pct(c.pass_at_1_ci_high)}]" if c.pass_at_1_ci_low is not None else NA
        track_c_rows = [
            ["Pass@1 (95% bootstrap CI)", f"{_pct(c.pass_at_1)} {ci_txt}"],
            [f"Pass^{k} (all {k} trials)", _pct(c.pass_pow_k)],
            [f"Pass@{k} (any of {k})", _pct(c.pass_at_k)],
            ["Trials per task", str(k)],
        ] + track_c_rows[1:]
    tables.append(
        Table(
            "Quality & FrontierCode Reliability (Track C)",
            ["Metric", "Value"],
            track_c_rows,
        )
    )
    if b.fidelity is not None:
        fid = b.fidelity
        doms = fid.get("domain_rates") or {}
        dom_str = ", ".join(f"{k}: {100 * float(v):.0f}%" for k, v in sorted(doms.items())) if doms else NA
        tables.append(
            Table(
                "Quantization Fidelity & Logit Calibration (Track Q)",
                ["Metric", "Value"],
                [
                    ["Greedy exact-match (T=0.0)", f"{fid.get('exact_passed', 0)}/{fid.get('exact_total', 0)} ({_pct(c.fidelity_exact_rate)})"],
                    ["Domain exact-match", dom_str],
                    ["KL divergence vs ref", _f(c.kl_vs_ref, "{:.5f}")],
                    ["Top-1 logit agreement", _pct(c.top1_agreement_vs_ref)],
                    ["Mean NLL vs ref top-1", _f(c.mean_nll, "{:.4f}")],
                    ["Logprobs probes", f"{fid.get('logit_probe_count', 0)} (logprobs={'yes' if fid.get('has_logprobs') else 'no'})"],
                ],
            )
        )
    if b.envelope:
        env_rows = []
        for p in sorted(b.envelope, key=lambda p: (p.mode, p.n_sessions, p.max_in_flight, p.context_tokens)):
            env_rows.append([
                p.mode,
                p.prefix_mode,
                str(p.n_sessions),
                str(p.max_in_flight),
                _ctx_label(p.context_tokens),
                f"{p.ok_requests}/{p.total_requests}",
                p.zone,
                str(p.hot_cache_evictions),
                str(p.ssd_loads),
                _f(p.round1_ttft_p50_s, suffix=" s"),
                _f(p.round2_ttft_p50_s, suffix=" s"),
                _f(p.round2_ttft_p95_s, suffix=" s"),
                _f(p.round2_cached_frac_mean, "{:.1%}") if _num(p.round2_cached_frac_mean) is not None else NA,
                _f(p.peak_wired_gb, "{:.1f}"),
                _f(p.swap_delta_mb, "{:.0f}"),
            ])
        tables.append(
            Table(
                "Joint Subagent × Context Envelope (Track D)",
                [
                    "Mode", "Prefix", "Sessions", "In-flight", "Context", "OK", "Zone",
                    "Hot evictions", "SSD loads", "R1 TTFT p50", "R2 TTFT p50", "R2 TTFT p95",
                    "R2 cached", "Peak wired GB", "Swap MB",
                ],
                env_rows,
            )
        )
    if q:
        cats: dict[str, list[bool]] = {}
        for t in b.agentic:
            cats.setdefault(t.category or "uncategorized", []).append(bool(t.passed))
        tables.append(
            Table(
                "Per-Category Pass Rate",
                ["Category", "Trials", "Passed", "Pass rate"],
                [[k, str(len(v)), str(sum(v)), _pct(_safe_div(sum(v), len(v)))] for k, v in sorted(cats.items())],
            )
        )
        tables.append(
            Table(
                "Failure Taxonomy",
                ["Class", "Trials", "Share"],
                [[k if k != "none" else "passed", str(v), _pct(_safe_div(v, len(b.agentic)))] for k, v in c.failure_taxonomy.items()],
            )
        )

    lat = []
    if b.agentic:
        lat += [
            ["Agentic TTFT p50 (median over trials)", _f(_median(t.ttft_p50_s for t in b.agentic), suffix=" s")],
            ["Agentic TTFT p95 (worst trial)", _f(_max(t.ttft_p95_s for t in b.agentic), suffix=" s")],
            ["Decode tok/s median", _f(_median(t.decode_tps_median for t in b.agentic), "{:.1f}")],
            ["Decode tok/s p95-low (worst trial)", _f(min(_clean(t.decode_tps_p95_low for t in b.agentic), default=None), "{:.1f}")],
            ["Median trial wall time", _f(_median(t.wall_s for t in b.agentic), "{:.0f}", " s")],
        ]
    if b.concurrency:
        lat.append(["Turn-2 TTFT p99 (worst N)", _f(_max(p.turn2_ttft_p99_s for p in b.concurrency), suffix=" s")])
        lat.append(["Peak aggregate decode tok/s", _f(_max(p.aggregate_decode_tps for p in b.concurrency), "{:.1f}")])
    lat += [
        ["Warm TTFT p50 (card)", _f(c.warm_ttft_p50_s, suffix=" s")],
        ["Cold TTFT @64K", _f(c.cold_ttft_64k_s, suffix=" s")],
        ["Cold prefill @64K", _f(c.prefill_64k_tps, "{:.0f}", " tok/s")],
        ["KV prefix-cache hit", _f(c.kv_prefix_cache_hit_pct, "{:.1f}", "%")],
        ["Decode retention @ max healthy ctx", _f(c.decode_retention_max_ctx_pct, "{:.1f}", "%")],
    ]
    tables.append(Table("Latency & Throughput Tails", ["Metric", "Value"], lat))

    tables.append(
        Table(
            "Memory, Swap & Panic Health",
            ["Invariant", "Observed", "Status"],
            [
                ["Peak wired memory", _f(c.peak_wired_gb, suffix=" GB"), "PASS" if c.peak_wired_gb <= healthy_wired_gb else "FAIL"],
                ["Metal wired cap headroom", _f(cap_gb - c.peak_wired_gb, suffix=" GB"), "PASS" if c.peak_wired_gb < cap_gb else "FAIL"],
                ["Swap growth (sum over runs)", _f(c.swap_mb_total, "{:.1f}" if 0 < c.swap_mb_total < 1 else "{:.0f}", " MB"), "PASS" if b.swap_healthy else "FAIL"],
                ["Kernel panics", str(c.panics_total), "PASS" if c.panics_total == 0 else "FAIL"],
            ],
        )
    )

    tables.append(
        Table(
            "Composite Efficiency",
            ["Metric", "Value"],
            [
                ["Quality per GB (Pass@1 pp / peak wired GB)", _f(c.quality_per_gb, "{:.3f}") if q else NA],
                ["Solved tasks per hour", _f(c.solved_tasks_per_hour, "{:.2f}") if q else NA],
                ["Median tokens to solution", _f(c.median_tokens_to_solution, "{:,.0f}") if q and c.tasks_passed else NA],
            ],
        )
    )
    return tables


def render_card_md(b: ModelBundle, generated: str) -> str:
    c = b.card
    out = [
        f"# M5-Bench Model Card: `{c.model_id}`",
        "",
        f"_Generated {generated} by `m5bench report`._",
        "",
        f"> **Verdict:** {c.verdict}",
        "",
    ]
    out += [table_to_md(t) for t in card_tables(b)]
    out += ["## Verdict", "", c.verdict, ""]
    return "\n".join(out)


# --------------------------------------------------------------------------------------
# Leaderboard
# --------------------------------------------------------------------------------------


def leaderboard_table(bundles: Sequence[ModelBundle]) -> Table:
    show_v2 = any(b.fidelity is not None or (b.card.trials_per_task or 0) > 1 for b in bundles)
    rows = []
    for i, b in enumerate(leaderboard_order(bundles), 1):
        c = b.card
        q = b.has_quality
        row = [
            str(i), c.model_id, c.quant, _pct(c.pass_at_1) if q else NA, f"{c.tasks_passed}/{c.tasks_total}" if q else NA,
        ]
        if show_v2:
            row += [
                _pct(c.pass_pow_k) if (q and c.pass_pow_k is not None) else NA,
                _pct(c.fidelity_exact_rate) if c.fidelity_exact_rate is not None else NA,
                _f(c.kl_vs_ref, "{:.4f}") if c.kl_vs_ref is not None else NA,
            ]
        row += [
            _pct(c.blocker_pass_rate) if q else NA, _pct(c.reverse_test_pass_rate) if q else NA,
            _f(c.warm_ttft_p50_s, suffix=" s"), _f(c.decode_tps_median, "{:.1f}"), _f(c.peak_wired_gb, "{:.1f}"),
            str(c.max_subagents_no_purge), c.healthy_ctx_label or NA, _f(c.quality_per_gb, "{:.3f}") if q else NA,
            "OK" if b.healthy else "FAIL", "".join(b.tracks),
        ]
        rows.append(row)
    headers = ["#", "Model", "Quant", "Pass@1", "Tasks"]
    if show_v2:
        headers += ["Pass^k", "Greedy Q", "KL vs ref"]
    headers += ["Blockers", "Reverse", "Warm TTFT p50", "Decode tok/s", "Peak wired GB",
                "Max subagents", "Healthy ctx", "Quality/GB", "Health", "Tracks"]
    return Table(
        "Leaderboard",
        headers,
        rows,
        note="Sorted by Pass@1 (desc), then warm TTFT (asc), decode tok/s (desc), peak wired GB (asc). "
             "Models missing Track C are ranked after fully evaluated models.",
    )


def recommend(bundles: Sequence[ModelBundle]) -> tuple[ModelBundle | None, list[str]]:
    """Pick the recommended config: best-ranked model satisfying all health invariants."""
    ordered = leaderboard_order(bundles)
    healthy = [b for b in ordered if b.healthy]
    lines: list[str] = []
    pick = next((b for b in healthy if b.has_quality), None) or (healthy[0] if healthy else None)
    if pick is None:
        _, fallback_healthy_gb = _bundles_wired_limits(ordered)
        lines.append("No evaluated configuration satisfies the health invariants "
                     f"(0 MB swap, 0 panics, peak wired <= {fallback_healthy_gb} GB). No recommendation is made.")
        return None, lines
    c, s = pick.card, pick.spec
    _, pick_healthy_gb = pick.wired_limits
    hot = s.hot_cache_max_size
    subagents = c.max_subagents_no_purge
    n8 = c.max_subagents_no_purge_8gb
    if n8 is not None and n8 > subagents:
        # Only prefer the larger hot cache if it stays under the healthy wired threshold.
        wired_8gb = _max(p.peak_wired_gb for p in pick.concurrency
                         if _size_label(p.hot_cache_max_size) == "8GB" and p.n_concurrent <= n8)
        if wired_8gb is not None and wired_8gb <= pick_healthy_gb:
            hot, subagents = "8GB", n8
    lines += [
        f"**Recommended: `{c.model_id}`** ({c.quant}, {c.bits_per_weight:.2f} bpw on {c.engine}).",
        "",
        f"- Quality: Pass@1 {_pct(c.pass_at_1) if pick.has_quality else NA} "
        f"(blockers {_pct(c.blocker_pass_rate) if pick.has_quality else NA}, reverse tests {_pct(c.reverse_test_pass_rate) if pick.has_quality else NA}).",
        f"- Memory: peak wired {_f(c.peak_wired_gb, suffix=' GB')} (resident weights {_f(c.resident_weights_gb, suffix=' GB')}), "
        f"swap {_f(c.swap_mb_total, '{:.0f}', ' MB')}, panics {c.panics_total}.",
        f"- Runtime: `hot_cache_max_size = \"{hot}\"`, run up to **{subagents}** concurrent subagents without hot-cache purge, "
        f"keep context <= **{c.healthy_ctx_label or NA}**, `memory_guard_gb = {s.memory_guard_gb}`, "
        f"MTP {'enabled' if s.mtp_enabled else 'disabled'} (auto-parks under batch load).",
        f"- Latency: warm TTFT p50 {_f(c.warm_ttft_p50_s, suffix=' s')}, decode {_f(c.decode_tps_median, '{:.1f}', ' tok/s')}.",
    ]
    if not pick.has_quality:
        lines.append("- _Provisional: Track C (agentic quality) results are not available yet; recommendation is health/latency-only._")
    others = [b for b in healthy if b is not pick]
    if others:
        fastest = max(others + [pick], key=lambda b: b.card.decode_tps_median)
        leanest = min(others + [pick], key=lambda b: b.card.peak_wired_gb or math.inf)
        lines.append("")
        lines.append("Alternatives:")
        if fastest is not pick:
            lines.append(f"- Fastest healthy decode: `{fastest.card.model_id}` ({_f(fastest.card.decode_tps_median, '{:.1f}', ' tok/s')}).")
        if leanest is not pick:
            lines.append(f"- Leanest healthy footprint: `{leanest.card.model_id}` ({_f(leanest.card.peak_wired_gb, suffix=' GB')} peak wired).")
    rejected = [b for b in ordered if not b.healthy]
    if rejected:
        lines.append("")
        lines.append("Excluded (violated a health invariant): " + ", ".join(f"`{b.card.model_id}`" for b in rejected) + ".")
    return pick, lines


def render_leaderboard_md(bundles: Sequence[ModelBundle], generated: str, chart_rel: str = "charts") -> str:
    hw = _hardware_str(bundles[0].card.hardware) if bundles else "unknown"
    out = [
        "# M5-Bench Leaderboard",
        "",
        f"_Generated {generated}. Hardware: {hw}._",
        "",
        table_to_md(leaderboard_table(bundles)).replace("## Leaderboard\n\n", "", 1),
        "## Recommended Config on M5 Pro 64 GB",
        "",
    ]
    out += recommend(bundles)[1]
    out += ["", "## Charts", ""]
    has_v2_chart = any(b.fidelity is not None or (b.card.trials_per_task or 0) > 1 for b in bundles)
    for name in CHART_NAMES:
        if name == "quant_fidelity_and_reliability" and not has_v2_chart:
            continue
        out.append(f"![{name}]({chart_rel}/{name}.png)")
        out.append("")
    if any(b.envelope for b in bundles):
        out.append(f"![{ENVELOPE_CHART_NAME}]({chart_rel}/{ENVELOPE_CHART_NAME}.png)")
        out.append("")
    out += ["## Model Cards", ""]
    out += [f"- [`{b.card.model_id}`](cards/{b.card.model_id}.md): {b.card.verdict}" for b in leaderboard_order(bundles)]
    out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------------------------
# Charts
# --------------------------------------------------------------------------------------


def _plt():
    import matplotlib

    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt

    return plt


_STYLE = {
    "figure.dpi": 100,
    "savefig.dpi": 200,
    "font.size": 9.5,
    "axes.titlesize": 11,
    "axes.titleweight": "bold",
    "axes.labelsize": 9.5,
    "axes.grid": True,
    "grid.alpha": 0.3,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "legend.fontsize": 8,
    "legend.frameon": False,
    "svg.fonttype": "none",
}

_FAIL_COLORS = {
    "none": "#2ca02c",
    "execution": "#d62728",
    "coherence": "#ff7f0e",
    "verification": "#9467bd",
    "infrastructure": "#7f7f7f",
}


def _colors(n: int) -> list:
    plt = _plt()
    cmap = plt.get_cmap("tab10")
    return [cmap(i % 10) for i in range(max(n, 1))]


def _save(fig, charts_dir: Path, name: str) -> Path:
    png = charts_dir / f"{name}.png"
    fig.savefig(png, bbox_inches="tight", facecolor="white")
    fig.savefig(charts_dir / f"{name}.svg", bbox_inches="tight", facecolor="white")
    _plt().close(fig)
    return png


def _placeholder(ax, msg: str) -> None:
    ax.text(0.5, 0.5, msg, ha="center", va="center", transform=ax.transAxes, fontsize=11, color="#666666")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.grid(False)


def chart_pareto(bundles: Sequence[ModelBundle], charts_dir: Path) -> Path:
    plt = _plt()
    with plt.rc_context(_STYLE):
        fig, ax = plt.subplots(figsize=(8, 5.4))
        pts = [b for b in bundles if b.has_quality and b.card.peak_wired_gb > 0]
        if not pts:
            _placeholder(ax, "Pareto chart pending: no Track C (agentic) results yet")
            ax.set_title("Quality vs Memory Pareto Frontier")
        else:
            cols = _colors(len(pts))
            solve = [b.median_solve_wall_s or 0.0 for b in pts]
            smax = max(solve) or 1.0
            # Sort left-to-right and stagger callouts so adjacent points never collide.
            order_idx = {b.card.model_id: idx for idx, b in enumerate(sorted(pts, key=lambda item: (item.card.peak_wired_gb, -item.card.pass_at_1)))}
            offsets = [(-16, 22, "right"), (16, 20, "left"), (-14, -28, "right"), (14, -24, "left")]
            for b, col, sv in zip(pts, cols, solve):
                x, y = b.card.peak_wired_gb, b.card.pass_at_1 * 100
                size = 120 + 900 * (sv / smax)
                ax.scatter(x, y, s=size, color=col, alpha=0.55, edgecolor="black", linewidth=0.8, zorder=3)
                dx, dy, ha = offsets[order_idx[b.card.model_id] % len(offsets)]
                label = f"{b.card.model_id}\n{b.card.quant}" + (f" | {sv:.0f}s solve" if sv else "")
                ax.annotate(
                    label,
                    (x, y),
                    xytext=(dx, dy),
                    textcoords="offset points",
                    ha=ha,
                    va="center",
                    fontsize=8,
                    arrowprops=dict(arrowstyle="-", color="#666666", lw=0.7),
                    zorder=4,
                )
            # Pareto frontier: minimise memory, maximise quality.
            frontier, best = [], -math.inf
            for b in sorted(pts, key=lambda b: (b.card.peak_wired_gb, -b.card.pass_at_1)):
                if b.card.pass_at_1 > best:
                    frontier.append(b)
                    best = b.card.pass_at_1
            if len(frontier) > 1:
                ax.step([b.card.peak_wired_gb for b in frontier], [b.card.pass_at_1 * 100 for b in frontier],
                        where="post", color="black", linestyle="--", linewidth=1, alpha=0.7, label="Pareto frontier", zorder=2)
            cap_gb, healthy_gb = _bundles_wired_limits(pts)
            ax.axvline(healthy_gb, color="#e6a700", linestyle=":", linewidth=1.3, label=f"{healthy_gb} GB healthy threshold")
            ax.axvline(cap_gb, color="#d62728", linestyle="-.", linewidth=1.3,
                       label=f"{cap_gb:.0f} GiB Metal wired cap ({cap_gb:.1f} GB)")
            xs = [b.card.peak_wired_gb for b in pts]
            ax.set_xlim(min(xs) - 5.5, max(max(xs), cap_gb) + 3.5)
            ys = [b.card.pass_at_1 * 100 for b in pts]
            ax.set_ylim(max(0, min(ys) - 18), min(105, max(ys) + 18))
            ax.set_xlabel("Peak wired memory (GB)")
            ax.set_ylabel("Pass@1 (%)")
            ax.set_title("Quality vs Memory Pareto Frontier (bubble size = median solve time)")
            ax.legend(loc="lower right")
        return _save(fig, charts_dir, "pareto_quality_vs_memory")


def chart_concurrency(bundles: Sequence[ModelBundle], charts_dir: Path) -> Path:
    plt = _plt()
    with plt.rc_context(_STYLE):
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5))
        pts = [b for b in bundles if b.concurrency]
        if not pts:
            _placeholder(ax1, "No Track A (concurrency) results yet")
            _placeholder(ax2, "No Track A (concurrency) results yet")
        else:
            cols = _colors(len(pts))
            markers = {"2GB": "o", "8GB": "s"}
            ax2b = ax2.twinx()
            ax2b.spines["right"].set_visible(True)
            seen_nmax: dict[int, list[str]] = {}
            for b, col in zip(pts, cols):
                sizes = sorted({_size_label(p.hot_cache_max_size) for p in b.concurrency})
                for sz in sizes:
                    ser = sorted((p for p in b.concurrency if _size_label(p.hot_cache_max_size) == sz), key=lambda p: p.n_concurrent)
                    ls = "-" if sz == _size_label(b.spec.hot_cache_max_size) else "--"
                    ax1.plot([p.n_concurrent for p in ser], [p.hot_cache_evictions for p in ser], ls, marker=markers.get(sz, "^"),
                             color=col, label=f"{b.card.model_id} @ {sz}")
                nmax = b.card.max_subagents_no_purge
                if nmax:
                    ax1.axvline(nmax, color=col, alpha=0.22, linewidth=6, zorder=0)
                    seen_nmax.setdefault(nmax, []).append(b.card.model_id.rsplit("-", 1)[-1])
                ser = sorted((p for p in b.concurrency if _size_label(p.hot_cache_max_size) == _size_label(b.spec.hot_cache_max_size))
                             or b.concurrency, key=lambda p: p.n_concurrent)
                ns = [p.n_concurrent for p in ser]
                ax2.plot(ns, [_num(p.turn2_ttft_p50_s) for p in ser], "-o", color=col, label=f"{b.card.model_id} TTFT p50")
                ax2.plot(ns, [_num(p.turn2_ttft_p95_s) for p in ser], "--^", color=col, alpha=0.8, label=f"{b.card.model_id} TTFT p95")
                ax2b.plot(ns, [_num(p.aggregate_decode_tps) for p in ser], ":s", color=col, alpha=0.9, label=f"{b.card.model_id} agg decode")
                parked = [p for p in ser if p.mtp_parked]
                if parked:
                    ax2b.scatter([p.n_concurrent for p in parked], [_num(p.aggregate_decode_tps) for p in parked],
                                 facecolors="none", edgecolors="black", s=90, zorder=5)
            for nmax, ids in sorted(seen_nmax.items()):
                ax1.annotate(f"no-purge N={nmax} ({','.join(ids)})", (nmax, 0), xytext=(5, 10), textcoords="offset points",
                             color="#333333", fontsize=7.5, rotation=90, va="bottom")
            ax1.set_xlabel("Active subagents N")
            ax1.set_ylabel("Hot-cache evictions")
            ax1.set_title("Hot-Cache Purge vs Concurrency")
            ax1.legend(loc="upper left", fontsize=7.5)
            ax2.set_xlabel("Active subagents N")
            ax2.set_ylabel("Turn-2 TTFT (s)")
            ax2b.set_ylabel("Aggregate decode (tok/s)")
            ax2b.grid(False)
            ax2.set_title("Turn-2 TTFT tails & Aggregate Decode (open ring = MTP parked)")
            h1, l1 = ax2.get_legend_handles_labels()
            h2, l2 = ax2b.get_legend_handles_labels()
            ax2.legend(h1 + h2, l1 + l2, loc="upper center", bbox_to_anchor=(0.48, -0.15), fontsize=7, ncol=2)
        fig.suptitle("Track A: Concurrency & Cache-Purge Envelope", fontweight="bold")
        fig.tight_layout()
        return _save(fig, charts_dir, "concurrency_cache_purge")


def chart_context(bundles: Sequence[ModelBundle], charts_dir: Path) -> Path:
    plt = _plt()
    with plt.rc_context(_STYLE):
        fig, axes = plt.subplots(1, 3, figsize=(15, 4.8))
        pts = [b for b in bundles if b.context]
        if not pts:
            for ax in axes:
                _placeholder(ax, "No Track B (context) results yet")
        else:
            cols = _colors(len(pts))
            cap_gb, healthy_gb = _bundles_wired_limits(pts)
            all_tokens: set[int] = set()
            wired_vals: list[float] = []
            hp_offsets = [(8, -12, "left"), (-10, 10, "right"), (-10, -14, "right"), (8, 8, "left")]
            for idx, (b, col) in enumerate(zip(pts, cols)):
                _, b_healthy_gb = b.wired_limits
                ser_all = sorted(b.context, key=lambda p: p.target_tokens)
                # Only plot executed points so preventive zero-token stops don't plunge curves to 0.
                ser = [p for p in ser_all if (p.actual_prompt_tokens or 0) > 0 or (_num(p.peak_wired_gb) or 0) > 0]
                xs = [p.target_tokens for p in ser]
                all_tokens.update(xs)
                ys_w = [_num(p.peak_wired_gb) for p in ser]
                wired_vals.extend(v for v in ys_w if v is not None)
                axes[0].plot(xs, ys_w, "-o", color=col, label=b.card.model_id)
                bad = [p for p in ser if not _ctx_point_healthy(p, b_healthy_gb)]
                if bad:
                    axes[0].scatter([p.target_tokens for p in bad], [_num(p.peak_wired_gb) for p in bad], marker="x", s=70,
                                    color="#d62728", zorder=5)
                axes[1].plot(xs, [_num(p.cold_prefill_tps) for p in ser], "-o", color=col, label=b.card.model_id)
                ret = [(p.target_tokens, _ratio_to_pct(_num(p.decode_retention_vs_64k))) for p in ser]
                ret = [(x, y) for x, y in ret if y is not None]
                if ret:
                    axes[2].plot([x for x, _ in ret], [y for _, y in ret], "-o", color=col, label=b.card.model_id)
                if b.max_healthy_ctx_point is not None:
                    hp = b.max_healthy_ctx_point
                    dx, dy, ha = hp_offsets[idx % len(hp_offsets)]
                    axes[0].annotate(f"max {b.card.healthy_ctx_label}", (hp.target_tokens, hp.peak_wired_gb),
                                     xytext=(dx, dy), textcoords="offset points", ha=ha, va="center", fontsize=7.5, color=col)
            axes[0].axhline(cap_gb, color="#d62728", linestyle="-.", linewidth=1.3,
                            label=f"{cap_gb:.0f} GiB Metal cap ({cap_gb:.1f} GB)")
            axes[0].axhline(healthy_gb, color="#e6a700", linestyle=":", linewidth=1.3, label=f"{healthy_gb} GB healthy")
            if wired_vals:
                axes[0].set_ylim(max(0.0, min(wired_vals) - 5.0), cap_gb + 2.5)
            axes[2].axhline(100, color="grey", linestyle=":", linewidth=1)
            ticks = sorted(t for t in all_tokens if t > 0)
            titles = ("Peak Wired Memory (x = unhealthy)", "Cold Prefill Throughput", "Decode Retention vs 64K")
            ylabels = ("Peak wired (GB)", "Cold prefill (tok/s)", "Decode retention (%)")
            legend_locs = ("lower right", "lower left", "lower left")
            for ax, title, yl, lloc in zip(axes, titles, ylabels, legend_locs):
                if ticks and min(ticks) > 0:
                    ax.set_xscale("log", base=2)
                    ax.set_xticks(ticks)
                    ax.set_xticklabels([_ctx_label(t) for t in ticks], rotation=45)
                    ax.minorticks_off()
                ax.set_xlabel("Context depth (tokens)")
                ax.set_ylabel(yl)
                ax.set_title(title)
                if ax.get_legend_handles_labels()[0]:
                    ax.legend(loc=lloc, fontsize=7.5)
                else:
                    ax.text(0.5, 0.5, "no data", ha="center", va="center", transform=ax.transAxes, color="#666666")
        fig.suptitle("Track B: Context Health Envelope", fontweight="bold")
        fig.tight_layout()
        return _save(fig, charts_dir, "context_health_envelope")


def chart_taxonomy(bundles: Sequence[ModelBundle], charts_dir: Path) -> Path:
    plt = _plt()
    with plt.rc_context(_STYLE):
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5), gridspec_kw={"width_ratios": [1, 1.3]})
        pts = [b for b in leaderboard_order(bundles) if b.has_quality]
        if not pts:
            _placeholder(ax1, "No Track C (agentic) results yet")
            _placeholder(ax2, "No Track C (agentic) results yet")
        else:
            names = [b.card.model_id for b in pts]
            y = list(range(len(pts)))
            left = [0.0] * len(pts)
            for k in TAXONOMY_KEYS:
                vals = [100 * _safe_div(b.card.failure_taxonomy.get(k, 0), len(b.agentic)) for b in pts]
                ax1.barh(y, vals, left=left, color=_FAIL_COLORS[k], label="passed" if k == "none" else k, edgecolor="white", linewidth=0.6)
                for yi, (l, v) in enumerate(zip(left, vals)):
                    if v >= 6:
                        ax1.text(l + v / 2, yi, f"{v:.0f}%", ha="center", va="center", fontsize=7.5, color="white", fontweight="bold")
                left = [a + v for a, v in zip(left, vals)]
            ax1.set_yticks(y)
            ax1.set_yticklabels(names)
            ax1.invert_yaxis()
            ax1.set_xlim(0, 100)
            ax1.set_xlabel("Share of trials (%)")
            ax1.set_title("Outcome Taxonomy per Model")
            ax1.legend(loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=5)
            ax1.grid(axis="y", visible=False)

            cats = sorted({t.category or "uncategorized" for b in pts for t in b.agentic})
            cols = _colors(len(pts))
            width = 0.8 / len(pts)
            for i, (b, col) in enumerate(zip(pts, cols)):
                rates = []
                for cat in cats:
                    sel = [t.passed for t in b.agentic if (t.category or "uncategorized") == cat]
                    rates.append(100 * _safe_div(sum(sel), len(sel)) if sel else 0.0)
                xs = [j + (i - (len(pts) - 1) / 2) * width for j in range(len(cats))]
                ax2.bar(xs, rates, width=width * 0.95, color=col, label=b.card.model_id)
            ax2.set_xticks(range(len(cats)))
            ax2.set_xticklabels(cats, rotation=20, ha="right")
            ax2.set_ylim(0, 122)
            ax2.set_ylabel("Pass rate (%)")
            ax2.set_title("Pass Rate by Task Category")
            ax2.legend(loc="upper left", ncol=2, fontsize=7.5)
            ax2.grid(axis="x", visible=False)
        fig.suptitle("Track C: Agentic Failure Taxonomy (Terminal-Bench 3-class + infrastructure)", fontweight="bold")
        fig.tight_layout()
        return _save(fig, charts_dir, "agentic_failure_taxonomy")


def chart_fidelity_reliability(bundles: Sequence[ModelBundle], charts_dir: Path) -> Path:
    plt = _plt()
    with plt.rc_context(_STYLE):
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.5, 5.0))
        pts = sorted(bundles, key=lambda b: b.card.bits_per_weight)
        pts = [b for b in pts if b.has_quality or b.fidelity]
        if not pts:
            _placeholder(ax1, "No Track Q or Track C results yet")
            _placeholder(ax2, "No Track Q logit probes yet")
        else:
            names = [b.card.quant or b.card.model_id for b in pts]
            xs = list(range(len(pts)))
            w = 0.25
            p1 = [b.card.pass_at_1 * 100.0 if b.has_quality else 0.0 for b in pts]
            yerr_low = [
                max(0.0, (b.card.pass_at_1 - (b.card.pass_at_1_ci_low if b.card.pass_at_1_ci_low is not None else b.card.pass_at_1)) * 100.0)
                if b.has_quality else 0.0
                for b in pts
            ]
            yerr_high = [
                max(0.0, ((b.card.pass_at_1_ci_high if b.card.pass_at_1_ci_high is not None else b.card.pass_at_1) - b.card.pass_at_1) * 100.0)
                if b.has_quality else 0.0
                for b in pts
            ]
            pk = [(b.card.pass_pow_k if b.card.pass_pow_k is not None else b.card.pass_at_1) * 100.0 if b.has_quality else 0.0 for b in pts]
            fq = [(b.card.fidelity_exact_rate or 0.0) * 100.0 for b in pts]

            ax1.bar([x - w for x in xs], p1, width=w, color="#1f77b4", label="Track C Pass@1 (±95% CI)")
            if any(yerr_low) or any(yerr_high):
                ax1.errorbar([x - w for x in xs], p1, yerr=[yerr_low, yerr_high], fmt="none", ecolor="#0b3c5d", capsize=3, elinewidth=1.2)
            ax1.bar(xs, pk, width=w, color="#2ca02c", label="Track C Pass^k (all trials)")
            ax1.bar([x + w for x in xs], fq, width=w, color="#9467bd", label="Track Q Greedy Exact (T=0.0)")
            for offset, vals in ((-w, p1), (0.0, pk), (w, fq)):
                for x, v in zip(xs, vals):
                    if v > 0:
                        ax1.text(x + offset, v + 1.8, f"{v:.0f}%", ha="center", va="bottom", fontsize=7.5)
            ax1.set_xticks(xs)
            ax1.set_xticklabels(names)
            ax1.set_ylim(0, 114)
            ax1.set_ylabel("Score (%)")
            ax1.set_title("Agentic Accuracy, Multi-Trial Consistency & Greedy Fidelity")
            ax1.legend(loc="lower right", fontsize=7.5)

            fid_pts = [b for b in pts if b.fidelity]
            if not fid_pts:
                _placeholder(ax2, "No Track Q logit probes yet")
            else:
                fxs = list(range(len(fid_pts)))
                fnames = [b.card.quant or b.card.model_id for b in fid_pts]
                kls = [float(b.card.kl_vs_ref or 0.0) for b in fid_pts]
                agrees = [float(b.card.top1_agreement_vs_ref or 0.0) * 100.0 for b in fid_pts]
                ax2.bar(fxs, kls, width=0.42, color="#ff7f0e", alpha=0.85, label="KL divergence D_KL(ref||quant) ↓")
                ax2.set_xticks(fxs)
                ax2.set_xticklabels(fnames)
                ax2.set_ylabel("KL divergence (nats, lower = closer to ref)")
                ax2.set_ylim(0, max(kls or [0.05]) * 1.25 + 0.01)
                ax2b = ax2.twinx()
                ax2b.plot(fxs, agrees, "-o", color="#0969da", linewidth=2, markersize=6, label="Top-1 token agreement (%) ↑")
                ax2b.set_ylabel("Top-1 agreement vs ref (%)")
                ax2b.set_ylim(max(0.0, min(agrees or [50.0]) - 10.0), 103.0)
                ax2b.grid(False)
                for x, klv, ag in zip(fxs, kls, agrees):
                    ax2.text(x, klv + max(kls or [0.05]) * 0.03, f"{klv:.4f}", ha="center", va="bottom", fontsize=7.5)
                    ax2b.annotate(f"{ag:.0f}%", (x, ag), xytext=(0, 6), textcoords="offset points", ha="center", fontsize=7.5, color="#0969da")
                h1, l1 = ax2.get_legend_handles_labels()
                h2, l2 = ax2b.get_legend_handles_labels()
                ax2.legend(h1 + h2, l1 + l2, loc="lower left", fontsize=7.5)
                ax2.set_title("Logit Drift vs High-Bit Reference (T=0.0 Logprobs)")
        fig.suptitle("Track Q + C: Quantization Fidelity, Logit Drift & Multi-Trial Reliability", fontweight="bold")
        fig.tight_layout()
        return _save(fig, charts_dir, "quant_fidelity_and_reliability")


def chart_envelope(bundles: Sequence[ModelBundle], charts_dir: Path) -> Path:
    plt = _plt()
    zone_codes = {"hot_ram": 0, "ssd_spill": 1, "throttled": 2, "rejected": 3, "unsafe": 4}
    zone_short = {"hot_ram": "HOT", "ssd_spill": "SSD", "throttled": "THR", "rejected": "REJ", "unsafe": "UNSAFE"}
    zone_colors = ["#2ca02c", "#1f77b4", "#ff7f0e", "#9467bd", "#d62728"]

    with plt.rc_context(_STYLE):
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.5, 5.4), gridspec_kw={"width_ratios": [1.15, 1.0]})
        pts = [b for b in bundles if b.envelope]
        if not pts:
            _placeholder(ax1, "No Track D (envelope) results yet")
            _placeholder(ax2, "No Track D (envelope) results yet")
        else:
            from matplotlib.colors import ListedColormap

            contexts = sorted({p.context_tokens for b in pts for p in b.envelope})
            series_keys: list[tuple[str, str, int, int]] = []
            for b in pts:
                seen_for_b = sorted({(p.mode, p.n_sessions, p.max_in_flight) for p in b.envelope})
                for mode, n_sess, m_fly in seen_for_b:
                    series_keys.append((b.card.model_id, mode, n_sess, m_fly))

            grid = [[-1 for _ in contexts] for _ in series_keys]
            annots = [["" for _ in contexts] for _ in series_keys]
            lookup_by_model = {b.card.model_id: {(p.mode, p.n_sessions, p.max_in_flight, p.context_tokens): p for p in b.envelope} for b in pts}

            for r_idx, (mid, mode, n_sess, m_fly) in enumerate(series_keys):
                lkp = lookup_by_model[mid]
                for c_idx, ctx in enumerate(contexts):
                    pt = lkp.get((mode, n_sess, m_fly, ctx))
                    if pt is None:
                        continue
                    grid[r_idx][c_idx] = zone_codes.get(pt.zone, 3)
                    short = zone_short.get(pt.zone, pt.zone[:3].upper())
                    annots[r_idx][c_idx] = f"{short}\n{pt.peak_wired_gb:.0f}G"

            import numpy as np
            arr = np.ma.masked_where(np.array(grid) < 0, np.array(grid))
            cmap = ListedColormap(zone_colors).with_extremes(bad="#eeeeee")
            ax1.imshow(arr, cmap=cmap, vmin=0, vmax=4, aspect="auto")
            for r_idx in range(len(series_keys)):
                for c_idx in range(len(contexts)):
                    txt = annots[r_idx][c_idx]
                    if txt:
                        ax1.text(c_idx, r_idx, txt, ha="center", va="center", fontsize=7.5, color="white", fontweight="bold")
            ax1.set_xticks(range(len(contexts)))
            ax1.set_xticklabels([_ctx_label(c) for c in contexts])
            ax1.set_yticks(range(len(series_keys)))
            ax1.set_yticklabels([f"{mid.rsplit('-', 1)[-1]} {mode} N{n}:M{m}" for mid, mode, n, m in series_keys], fontsize=8)
            ax1.set_xlabel("Context depth (tokens)")
            ax1.set_title("2D N × Context Operating Zone Matrix")
            ax1.grid(False)

            cols = _colors(len(pts))
            all_ctx: set[int] = set()
            for b, col in zip(pts, cols):
                qname = b.card.quant or b.card.model_id
                stag_groups = sorted({p.max_in_flight for p in b.envelope if p.mode == "staggered"})
                for m_idx, m_fly in enumerate(stag_groups):
                    ser = sorted((p for p in b.envelope if p.mode == "staggered" and p.max_in_flight == m_fly and p.round2_ttft_p50_s > 0), key=lambda p: p.context_tokens)
                    if not ser:
                        continue
                    xs = [p.context_tokens for p in ser]
                    all_ctx.update(xs)
                    ls = "-" if m_idx == 0 else "--"
                    ax2.plot(xs, [p.round2_ttft_p50_s for p in ser], ls, marker="o", color=col, label=f"{qname} stag M={m_fly} p50")
                    ax2.scatter(xs, [p.round2_ttft_p95_s for p in ser], marker="^", color=col, alpha=0.6, s=36)
                burst_ser = sorted((p for p in b.envelope if p.mode == "burst" and p.n_sessions == 4 and p.round2_ttft_p50_s > 0), key=lambda p: p.context_tokens)
                if burst_ser:
                    xs = [p.context_tokens for p in burst_ser]
                    all_ctx.update(xs)
                    ax2.plot(xs, [p.round2_ttft_p50_s for p in burst_ser], ":", marker="s", color=col, alpha=0.8, label=f"{qname} burst N=4 p50")
            ticks = sorted(t for t in all_ctx if t > 0)
            if ticks:
                ax2.set_xscale("log", base=2)
                ax2.set_xticks(ticks)
                ax2.set_xticklabels([_ctx_label(t) for t in ticks])
                ax2.minorticks_off()
            ax2.set_xlabel("Context depth (tokens)")
            ax2.set_ylabel("Round-2 TTFT (s)")
            ax2.set_title("Round-2 SSD-Spill Reload TTFT (p50 lines, p95 triangles)")
            if ax2.get_legend_handles_labels()[0]:
                ax2.legend(loc="upper left", fontsize=7.5)
            else:
                _placeholder(ax2, "No Round-2 TTFT samples recorded")
        fig.suptitle("Track D: Joint Subagent × Context Envelope & Staggered SSD-Spill", fontweight="bold")
        fig.tight_layout()
        return _save(fig, charts_dir, ENVELOPE_CHART_NAME)


def generate_charts(bundles: Sequence[ModelBundle], charts_dir: Path) -> dict[str, Path]:
    charts_dir.mkdir(parents=True, exist_ok=True)
    fns: dict[str, Callable[[Sequence[ModelBundle], Path], Path]] = {
        "pareto_quality_vs_memory": chart_pareto,
        "concurrency_cache_purge": chart_concurrency,
        "context_health_envelope": chart_context,
        "agentic_failure_taxonomy": chart_taxonomy,
    }
    if any(b.fidelity is not None or (b.card.trials_per_task or 0) > 1 for b in bundles):
        fns["quant_fidelity_and_reliability"] = chart_fidelity_reliability
    if any(b.envelope for b in bundles):
        fns[ENVELOPE_CHART_NAME] = chart_envelope
    return {name: fn(bundles, charts_dir) for name, fn in fns.items()}


# --------------------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------------------

_CSS = """
:root{--bg:#ffffff;--fg:#1b1f24;--muted:#57606a;--card:#f6f8fa;--border:#d0d7de;--accent:#0969da;--ok:#1a7f37;--bad:#cf222e}
@media (prefers-color-scheme: dark){:root{--bg:#0d1117;--fg:#e6edf3;--muted:#8b949e;--card:#161b22;--border:#30363d;--accent:#4493f8;--ok:#3fb950;--bad:#f85149}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 -apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",Helvetica,Arial,sans-serif}
main{max-width:1180px;margin:0 auto;padding:32px 24px 64px}
h1{font-size:28px;margin:0 0 4px}h2{margin-top:44px;padding-bottom:6px;border-bottom:1px solid var(--border)}h3{margin-top:26px}
.sub,.note{color:var(--muted)}.empty{color:var(--muted);font-style:italic}
nav{display:flex;flex-wrap:wrap;gap:8px;margin:18px 0}
nav a{color:var(--accent);text-decoration:none;border:1px solid var(--border);border-radius:999px;padding:3px 12px;font-size:13px}
.tw{overflow-x:auto;margin:10px 0}
table{border-collapse:collapse;font-size:13px;width:100%}
th,td{border:1px solid var(--border);padding:6px 9px;text-align:left;white-space:nowrap}
th{background:var(--card);font-weight:600}
tbody tr:nth-child(even){background:var(--card)}
.rec{background:var(--card);border:1px solid var(--border);border-left:4px solid var(--ok);border-radius:8px;padding:12px 18px}
.verdict{background:var(--card);border-left:4px solid var(--accent);padding:10px 14px;border-radius:6px}
figure{margin:18px 0;background:#fff;border:1px solid var(--border);border-radius:8px;padding:10px}
figure img{width:100%;height:auto;display:block}
figcaption{color:#57606a;font-size:13px;margin-top:6px}
details{margin:16px 0;border:1px solid var(--border);border-radius:8px;padding:6px 16px}
summary{cursor:pointer;font-weight:600;font-size:17px;padding:6px 0}
code{background:var(--card);padding:1px 5px;border-radius:4px;font-size:90%}
footer{margin-top:48px;color:var(--muted);font-size:13px}
"""


def _md_inline_to_html(s: str) -> str:
    s = html.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
    s = re.sub(r"(?<!\w)_(.+?)_(?!\w)", r"<em>\1</em>", s)
    return s


def _lines_to_html(lines: Sequence[str]) -> str:
    out, in_list = [], False
    for ln in lines:
        if ln.startswith("- "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_md_inline_to_html(ln[2:])}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if ln.strip():
            out.append(f"<p>{_md_inline_to_html(ln)}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


def render_html(bundles: Sequence[ModelBundle], charts: dict[str, Path], generated: str, embed: bool = True) -> str:
    captions = {
        "pareto_quality_vs_memory": "Pass@1 vs peak wired memory; bubble area scales with median solve time.",
        "concurrency_cache_purge": "Hot-cache evictions and Turn-2 TTFT / aggregate decode as concurrent subagents grow.",
        "context_health_envelope": "Peak wired memory, cold prefill and decode retention vs context depth.",
        "agentic_failure_taxonomy": "Outcome taxonomy and per-category pass rate for Track C trials.",
        "quant_fidelity_and_reliability": "Track C Pass@1 ± 95% CI, multi-trial Pass^k consistency, Track Q greedy exact match, and logit KL drift vs reference.",
        ENVELOPE_CHART_NAME: "Joint N × Context operating zones (hot RAM, SSD spill, throttled, rejected, unsafe) and Round-2 SSD-spill reload TTFT.",
    }
    hw = _hardware_str(bundles[0].card.hardware) if bundles else "unknown"
    ordered = leaderboard_order(bundles)
    body = [
        "<h1>M5-Bench Report</h1>",
        f"<p class='sub'>Generated {html.escape(generated)} &middot; Hardware: {html.escape(hw)} &middot; {len(bundles)} model(s)</p>",
        "<nav><a href='#leaderboard'>Leaderboard</a><a href='#recommendation'>Recommendation</a><a href='#charts'>Charts</a>"
        + "".join(f"<a href='#card-{html.escape(b.card.model_id)}'>{html.escape(b.card.model_id)}</a>" for b in ordered)
        + "</nav>",
        "<h2 id='leaderboard'>Leaderboard</h2>",
        table_to_html(leaderboard_table(bundles)).split("\n", 1)[1],
        "<h2 id='recommendation'>Recommended Config on M5 Pro 64 GB</h2>",
        f"<div class='rec'>{_lines_to_html(recommend(bundles)[1])}</div>",
        "<h2 id='charts'>Charts</h2>",
    ]
    for name in list(CHART_NAMES) + [ENVELOPE_CHART_NAME]:
        p = charts.get(name)
        if p is None or not p.is_file():
            continue
        src = ("data:image/png;base64," + base64.b64encode(p.read_bytes()).decode("ascii")) if embed else f"charts/{p.name}"
        body.append(f"<figure><img alt='{name}' src='{src}'><figcaption>{html.escape(captions.get(name, name))}</figcaption></figure>")
    body.append("<h2>Model Cards</h2>")
    for b in ordered:
        mid = html.escape(b.card.model_id)
        body.append(f"<details id='card-{mid}' open><summary>{mid} &middot; {html.escape(b.card.quant)}</summary>")
        body.append(f"<p class='verdict'><strong>Verdict:</strong> {html.escape(b.card.verdict)}</p>")
        body.extend(table_to_html(t, 4) for t in card_tables(b))
        body.append("</details>")
    body.append("<footer>M5-Bench &middot; see docs/METHODOLOGY.md for metric definitions and invariants.</footer>")
    return (
        "<!doctype html>\n<html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<meta name='color-scheme' content='light dark'>"
        f"<title>M5-Bench Report</title><style>{_CSS}</style></head>\n<body><main>\n"
        + "\n".join(body)
        + "\n</main></body></html>\n"
    )


# --------------------------------------------------------------------------------------
# Public entry point
# --------------------------------------------------------------------------------------


def generate_all_reports(models_dir: Path, results_dir: Path, hardware: dict | None = None) -> list[ModelCard]:
    """Aggregate all results into Model Cards, Leaderboard, charts and REPORT.html.

    Returns the list of :class:`ModelCard` in leaderboard order. Safe to call with
    partial results (any subset of Tracks A/B/C per model) or with no results at all.
    """
    models_dir, results_dir = Path(models_dir), Path(results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    bundles = leaderboard_order(collect_bundles(models_dir, results_dir, hardware))

    cards_dir = results_dir / "cards"
    cards_dir.mkdir(parents=True, exist_ok=True)
    for b in bundles:
        (cards_dir / f"{b.card.model_id}.md").write_text(render_card_md(b, generated))
        write_json(cards_dir / f"{b.card.model_id}.json", b.card)

    charts = generate_charts(bundles, results_dir / "charts")
    (results_dir / "LEADERBOARD.md").write_text(render_leaderboard_md(bundles, generated))
    (results_dir / "REPORT.html").write_text(render_html(bundles, charts, generated))
    return [b.card for b in bundles]


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m m5bench.report", description="Generate M5-Bench reports.")
    ap.add_argument("--models-dir", type=Path, default=Path("models"))
    ap.add_argument("--results-dir", type=Path, default=Path("results"))
    args = ap.parse_args(argv)
    cards = generate_all_reports(args.models_dir, args.results_dir)
    print(f"Generated reports for {len(cards)} model(s) under {args.results_dir}/")
    for c in cards:
        print(f"  - {c.model_id}: {c.verdict}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
