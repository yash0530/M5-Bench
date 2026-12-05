"""Typed data models and JSON helpers for M5-Bench."""
from __future__ import annotations

import dataclasses
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal


FailureClass = Literal["none", "execution", "coherence", "verification", "infrastructure"]


@dataclass
class ModelSpec:
    """Declarative specification for a local model + runtime arm."""

    id: str
    repo_id: str
    model_path: str
    family: str = "qwen4"
    engine: str = "omlx"
    quant: str = "oQ6e-mtp"
    bits_per_weight: float = 6.86
    backbone_bpw: float = 6.67
    architecture: str = "MoE 35B-A3B + 20.5B N-gram PLE + 2B MTP"
    qwen4_ple_ssd_offload: bool = True
    mtp_enabled: bool = True
    mtp_fixed_depth: int | None = 2
    a8_prefill_enabled: bool = True
    turboquant_kv_enabled: bool = False
    trust_remote_code: bool = True
    temperature: float = 1.0
    top_p: float = 0.95
    top_k: int = 20
    min_p: float = 0.0
    presence_penalty: float = 0.0
    repetition_penalty: float = 1.0
    reasoning_effort: str = "xhigh"
    preserve_thinking: bool = True
    memory_guard_gb: int = 46
    max_concurrent_requests: int = 8
    hot_cache_max_size: str = "2GB"
    paged_ssd_cache_max_size: str = "40GB"
    hot_cache_write_through: bool = True
    notes: str = ""

    @classmethod
    def from_toml(cls, path: str | Path) -> "ModelSpec":
        import tomllib

        data = tomllib.loads(Path(path).read_text())
        m = data.get("model", data)
        # Expand ~ cleanly without mutating symbolic defaults unless requested
        valid_fields = {f.name for f in dataclasses.fields(cls)}
        filtered = {k: v for k, v in m.items() if k in valid_fields}
        return cls(**filtered)

    def resolved_model_path(self) -> Path:
        return Path(self.model_path).expanduser().resolve()


@dataclass
class TaskSpec:
    """Harbor-compatible task metadata loaded from task.toml + instruction.md."""

    task_id: str
    category: str
    difficulty: str
    task_dir: Path
    instruction: str
    agent_timeout_sec: int = 300
    verifier_timeout_sec: int = 120
    max_turns: int = 25
    reverse_test_required: bool = False
    protected_paths: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)


@dataclass
class ConcurrencyPoint:
    """Single measurement at concurrency N (and hot-cache config) in Track A."""

    model_id: str
    n_concurrent: int
    prompt_prefix_tokens: int
    hot_cache_max_size: str
    all_ok: bool
    ok_count: int
    hot_cache_evictions: int
    hot_cache_hits: int
    hot_cache_promotions: int
    hot_cache_size_bytes: int
    hot_cache_max_bytes: int
    ssd_evictions: int
    ssd_loads: int
    ssd_saves: int
    ssd_write_drops: int
    ssd_inline_write_fallbacks: int
    gdn_checkpoint_loads: int
    gdn_checkpoint_walkbacks: int
    pressure_level_peak: str
    pressure_shrink_events: int
    mtp_parked: bool
    turn1_ttft_p50_s: float
    turn1_ttft_p95_s: float
    turn2_ttft_p50_s: float
    turn2_ttft_p95_s: float
    turn2_ttft_p99_s: float
    turn2_cached_frac_mean: float
    per_agent_decode_tps_mean: float
    aggregate_decode_tps: float
    peak_wired_gb: float
    peak_omlx_footprint_gb: float
    swap_delta_mb: float
    panics_delta: int
    errors: list[str] = field(default_factory=list)


@dataclass
class ContextPoint:
    """Single depth step measurement in Track B."""

    model_id: str
    target_tokens: int
    label: str
    actual_prompt_tokens: int
    ok: bool
    stopped_reason: str
    recall_hits: int
    recall_total: int
    matched_tokens: list[str]
    cold_ttft_s: float
    cold_prefill_tps: float
    warm_ttft_s: float | None
    warm_cached_tokens: int
    warm_cached_frac: float
    warm_decode_tps: float | None
    decode_retention_vs_64k: float | None
    peak_wired_gb: float
    free_gb_min: float
    swap_delta_mb: float
    pressure_level: str
    panics_delta: int


@dataclass
class TurnTelemetry:
    """Per-request timing & token telemetry recorded by Track C agent loop."""

    turn_idx: int
    prompt_tokens: int
    cached_tokens: int
    completion_tokens: int
    reasoning_tokens: int | None
    ttft_s: float
    wall_s: float
    prefill_tps: float | None
    decode_tps: float | None
    finish_reason: str
    tool_calls_count: int
    schema_errors: int = 0
    retry_triggered: bool = False


@dataclass
class AgenticTrialResult:
    """Full end-state + trajectory telemetry for a single Track C task trial."""

    model_id: str
    task_id: str
    category: str
    trial_idx: int
    reasoning_effort: str
    reward: float
    passed: bool
    blockers_passed: bool
    functional_pass: bool
    reverse_test_pass: bool | None
    regression_pass: bool
    scope_pass: bool
    first_try_pass: bool
    failure_class: FailureClass
    failure_detail: str
    wall_s: float
    turns_used: int
    total_prompt_tokens: int
    total_cached_tokens: int
    total_completion_tokens: int
    total_reasoning_tokens: int
    ttft_p50_s: float
    ttft_p95_s: float
    decode_tps_median: float
    decode_tps_p95_low: float
    schema_error_count: int
    step_repetition_count: int
    peak_wired_gb: float
    swap_delta_mb: float
    panics_delta: int
    turns: list[TurnTelemetry] = field(default_factory=list)
    verifier_report: dict[str, Any] = field(default_factory=dict)


@dataclass
class ModelCard:
    """Standardized publishable Apple-Silicon M5-Bench Model Card."""

    model_id: str
    repo_id: str
    quant: str
    bits_per_weight: float
    architecture: str
    engine: str
    hardware: dict[str, Any]
    resident_weights_gb: float
    max_subagents_no_purge: int
    max_subagents_no_purge_8gb: int | None
    max_healthy_ctx_tokens: int
    healthy_ctx_label: str
    pass_at_1: float
    tasks_passed: int
    tasks_total: int
    blocker_pass_rate: float
    reverse_test_pass_rate: float | None
    first_try_pass_rate: float
    schema_violation_rate: float
    cold_ttft_64k_s: float | None
    warm_ttft_p50_s: float
    prefill_64k_tps: float | None
    decode_tps_median: float
    kv_prefix_cache_hit_pct: float
    decode_retention_max_ctx_pct: float | None
    peak_wired_gb: float
    swap_mb_total: float
    panics_total: int
    median_tokens_to_solution: float
    solved_tasks_per_hour: float
    quality_per_gb: float
    failure_taxonomy: dict[str, int]
    verdict: str = ""
    pass_pow_k: float | None = None
    pass_at_k: float | None = None
    pass_at_1_ci_low: float | None = None
    pass_at_1_ci_high: float | None = None
    trials_per_task: int = 1
    fidelity_exact_rate: float | None = None
    kl_vs_ref: float | None = None
    top1_agreement_vs_ref: float | None = None
    mean_nll: float | None = None


@dataclass
class FidelityPromptResult:
    """Single prompt outcome in Track Q (zero-noise quantization fidelity)."""

    prompt_id: str
    domain: str  # "code" | "math" | "schema" | "multihop"
    mode: str    # "greedy" | "logit_probe"
    prompt_tokens: int
    cached_tokens: int
    completion_tokens: int
    ttft_s: float
    wall_s: float
    decode_tps: float | None
    passed: bool
    score: float
    expected: str
    response_text: str
    tokens: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class EnvelopePoint:
    """Single cell measurement in Track D (Joint Subagent × Context Operating Envelope)."""

    model_id: str
    mode: str  # "burst" | "staggered"
    prefix_mode: str  # "shared" | "independent"
    n_sessions: int
    max_in_flight: int
    context_tokens: int
    label: str
    rounds: int
    ok_requests: int
    total_requests: int
    all_ok: bool
    prefill_rejected_count: int
    prefill_throttled_events: int
    hot_cache_evictions: int
    ssd_loads: int
    ssd_saves: int
    ssd_evictions: int
    round1_ttft_p50_s: float
    round2_ttft_p50_s: float
    round2_ttft_p95_s: float
    round2_cached_frac_mean: float
    per_agent_decode_tps_mean: float
    aggregate_decode_tps: float
    peak_wired_gb: float
    peak_omlx_footprint_gb: float
    pressure_level_peak: str
    swap_delta_mb: float
    panics_delta: int
    zone: str  # "hot_ram" | "ssd_spill" | "throttled" | "rejected" | "unsafe"
    stopped_reason: str = ""


def to_json_dict(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj):
        return {k: to_json_dict(v) for k, v in asdict(obj).items()}
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, list):
        return [to_json_dict(v) for v in obj]
    if isinstance(obj, dict):
        return {k: to_json_dict(v) for k, v in obj.items()}
    return obj


def write_json(path: str | Path, obj: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(to_json_dict(obj), indent=2) + "\n")


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text())
