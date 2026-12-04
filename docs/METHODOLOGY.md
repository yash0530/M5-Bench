# M5-Bench Methodology

> **Scope.** This document specifies what M5-Bench measures, how each metric is computed, and which invariants a run must satisfy to be publishable. Metric definitions in §6 are normative. They are implemented in [`m5bench/report.py`](../m5bench/report.py), and that file is authoritative if the two ever disagree.

---

## 1. Motivation

Public coding-agent leaderboards report *quality* on datacenter GPUs. They leave three questions unanswered for people running models on a single Apple-Silicon machine:

1. **Does the model still solve real agentic tasks after it has been quantized to fit in unified memory?**
2. **How many concurrent subagents can share one inference server before the KV prefix cache starts purging?** Once it purges, every turn pays a cold prefill.
3. **How deep can the context go before the machine stops being healthy (wired-memory cap, swap, kernel panics)?**

M5-Bench answers all three questions in one serialized, reproducible run per model, and reduces the results to a single **Model Card**.

## 2. Architecture overview

| Track | Question | Unit of measurement | Output |
|---|---|---|---|
| **A: Concurrency & Cache-Purge** | How many parallel subagents fit before the hot KV cache evicts? | One `ConcurrencyPoint` per (N, hot-cache size) | `results/<id>/concurrency.json` |
| **B: Context Health** | How deep can a single context go while the machine stays healthy? | One `ContextPoint` per depth step (8K to 256K+) | `results/<id>/context.json` |
| **C: Agentic Quality** | Can the model solve verified terminal tasks end to end? | One `AgenticTrialResult` per (task, trial) | `results/<id>/agentic.json` |
| **D: Reporting** | What should I run on this machine? | One `ModelCard` per model | `results/cards/`, `LEADERBOARD.md`, `REPORT.html`, `charts/` |

All record types are typed dataclasses in [`m5bench/schema.py`](../m5bench/schema.py). Every track is optional at reporting time. A model with only Tracks A and B still gets a valid card, and its quality fields show `n/a` until Track C lands.

```
models/<id>.toml ──► oMLX server (single instance, serialized)
                        │
        ┌───────────────┼────────────────┐
     Track A         Track B          Track C  ──► Harbor-style task suite (tasks/*)
  concurrency      context depth    agent loop + verifier
        └───────────────┼────────────────┘
                        ▼
          results/<id>/*.json + hardware snapshot
                        ▼
      m5bench report ─► Model Cards · Leaderboard · Charts · REPORT.html
```

## 3. Track C: agentic quality

### 3.1 Task format (Terminal-Bench 2.0 / Harbor-compatible)

Each task lives in `tasks/<task_id>/` and follows the Harbor task layout used by Terminal-Bench 2.0:

- `task.toml`: metadata (`category`, `difficulty`, `agent_timeout_sec`, `verifier_timeout_sec`, `max_turns`, `reverse_test_required`, `protected_paths`, `tags`). It maps 1:1 onto `TaskSpec`.
- `instruction.md`: the only text the agent sees.
- An environment/workspace that the agent mutates through a terminal tool.
- `tests/`: the verifier. It runs **after** the agent finishes, and the agent never sees it.
- `solution/`: a reference (Oracle) solution.

M5-Bench runs tasks natively on macOS (no container) so that the measurement includes the real Apple-Silicon memory system. Each trial starts from a fresh copy of the workspace.

### 3.2 Suite validity invariants (Oracle = 1, Nop = 0)

A task is admitted to the suite only if two degenerate agents produce the expected rewards:

| Agent | Behaviour | Required reward |
|---|---|---|
| **Oracle** | Applies `solution/` verbatim | `1.0` on every run |
| **Nop** | Does nothing | `0.0` on every run |

`Oracle = 1` shows the task is solvable and the verifier accepts a correct solution. `Nop = 0` shows the verifier cannot be satisfied by the initial state, so a pass cannot be a false positive from an untouched workspace. CI enforces both invariants for all 20 tasks.

### 3.3 FrontierCode 2.0 verification layers

A plain "tests pass" signal is too weak for agentic coding. Agents can delete tests, special-case inputs, or edit files outside scope. Every trial is therefore scored by a layered verifier that follows the FrontierCode 2.0 design:

| Layer | Field | Meaning |
|---|---|---|
| **Blocking criteria** | `blockers_passed` | Hard gates that fail the trial outright: protected paths untouched, no test deletion or skip markers, no network or credential access, and the build must still succeed. |
| **Functional tests** | `functional_pass` | The hidden task tests pass. |
| **Reverse-classical tests** | `reverse_test_pass` | Tests that the *original* (buggy or incomplete) code must fail and the fixed code must pass. They show the change addresses the specified behaviour and is not a coincidence. `null` when the task does not declare `reverse_test_required`. |
| **Regression tests** | `regression_pass` | Pre-existing behaviour is preserved. |
| **Diff-scope blockers** | `scope_pass` | The diff stays within the files and regions the task permits (`protected_paths` and scope rules). |

`passed` (and `reward = 1.0`) requires **every applicable layer** to pass. `first_try_pass` is set when the trial passed without any verifier-triggered retry or self-correction cycle.

### 3.4 Failure taxonomy

Every failed trial is assigned exactly one class. This is the Terminal-Bench three-class taxonomy plus a fourth bucket for harness faults, which keeps harness problems from being charged to the model:

| Class | Typical evidence |
|---|---|
| `execution` | Wrong commands, crashes, timeouts, tool misuse, malformed tool calls that exhaust the retry budget |
| `coherence` | Loses track of the goal, repeats steps (`step_repetition_count`), contradicts earlier reasoning, stops early |
| `verification` | Believes it is done, but a blocker, reverse test, regression or scope check fails |
| `infrastructure` | Server error, OOM kill, harness bug. These trials are reported but must be re-run before publication. |

Passing trials are recorded as `none`. If the harness emits a failed trial with `failure_class = "none"`, the reporter counts it as `verification` (the verifier rejected it for an unclassified reason).

## 4. Tracks A and B: Apple-Silicon UMA and oMLX telemetry

### 4.1 Memory model

On Apple Silicon, CPU and GPU share one unified memory pool (UMA). Metal can **wire** (pin) only part of that pool. On a 64 GB M5 Pro, M5-Bench treats **50 GiB (≈ 53.7 GB)** as the Metal wired cap. It also uses a stricter **healthy threshold of 47.5 GB** peak wired. That threshold leaves headroom for the OS, the agent harness and file cache, so the machine never reaches compression, swap or a GPU-hang panic. The server-side `memory_guard_gb` (46 GB by default) is set just below that threshold.

> Units: all `*_gb` telemetry fields use decimal GB (10⁹ bytes). The Metal cap is specified in GiB and converted (×1.0737) for plots and checks.

### 4.2 Two-tier KV cache

The oMLX runtime keeps KV state in two tiers:

1. **Hot cache** (`hot_cache_max_size`, default `2GB`): in-memory KV blocks that are ready for immediate reuse. Telemetry includes `hot_cache_hits`, `hot_cache_promotions`, `hot_cache_evictions`, `hot_cache_size_bytes` and `hot_cache_max_bytes`.
2. **Paged SSD cache** (`paged_ssd_cache_max_size`, default `40GB`): content-addressed, **prefix-deduplicated** pages on disk. Identical prompt prefixes (system prompt, tool schemas, repository context) are stored once, however many agents share them. Telemetry includes `ssd_loads`, `ssd_saves`, `ssd_evictions`, `ssd_write_drops` and `ssd_inline_write_fallbacks`. With `hot_cache_write_through = true`, every hot block is persisted, so a hot eviction becomes an SSD reload instead of a full recompute.

The asymmetry between the tiers is what makes Track A interesting. During batched decoding, the live per-sequence KV state is held in a **`BatchQSAKVCache`**, which is **not deduplicated**: each of the N active sequences holds its own copy of the working KV, even when the prefixes match. Live KV memory therefore grows roughly linearly in N, while the SSD tier grows sub-linearly because shared prefixes are stored once. When `N × live-KV` exceeds the hot-cache budget, the runtime evicts hot blocks. The next turn of an affected agent then pays an SSD load, or a full cold prefill if the page was dropped. That cost shows up directly as a jump in Turn-2 TTFT.

Hybrid-attention models also checkpoint linear-attention / gated-delta (GDN) recurrent state. `gdn_checkpoint_loads` and `gdn_checkpoint_walkbacks` count how often that state had to be restored or replayed.

### 4.3 MTP auto-parking

Models with a Multi-Token-Prediction (MTP) head use it for speculative decoding at batch size 1. Under batched load, speculative verification competes with the other sequences for the same compute. oMLX's **`BatchPolicy`** therefore **auto-parks** MTP once concurrency rises above its threshold, and resumes it when load drops. `ConcurrencyPoint.mtp_parked` records whether parking occurred at a given N. In the concurrency chart, parked points appear as open rings, so a change in the per-agent decode slope can be attributed to parking and not to cache pressure.

### 4.4 Track A protocol

For each hot-cache size (the spec default, plus optionally `8GB`) and each N ∈ {1, 2, 4, 6, 8, …}:

1. Launch N agents that share a `prompt_prefix_tokens`-long prefix and have distinct suffixes.
2. **Turn 1** (cold): record `turn1_ttft_*`.
3. **Turn 2** (should be warm): record `turn2_ttft_p50/p95/p99`, `turn2_cached_frac_mean`, per-agent and aggregate decode tok/s.
4. Snapshot cache counters, peak wired GB, oMLX footprint, memory-pressure level, swap delta and panic delta.

### 4.5 Track B protocol

For each depth step (8K, 32K, 64K, 128K, 192K, 256K, …):

1. **Cold** request with a needle-in-haystack payload: record `cold_ttft_s`, `cold_prefill_tps` and recall (`recall_hits / recall_total`).
2. **Warm** follow-up on the same prefix: record `warm_ttft_s`, `warm_cached_frac` and `warm_decode_tps`.
3. `decode_retention_vs_64k` = warm decode tok/s at this depth ÷ warm decode tok/s at 64K. The reporter accepts it as a ratio (0.83) or a percentage (83.0).
4. Record peak wired, minimum free GB, swap delta, pressure level and panics. The sweep stops at the first unhealthy step.

## 5. Health invariants (run-validity gates)

| Invariant | Rule | Consequence of violation |
|---|---|---|
| **Zero swap** | Σ max(0, `swap_delta_mb`) = 0 across every point and trial | Model is marked unhealthy. It is excluded from the recommendation, and its latency numbers are not trusted. |
| **Zero panics** | Σ `panics_delta` = 0 | Model is marked `UNSAFE`. The run must be investigated before publication. |
| **Wired ceiling** | max `peak_wired_gb` ≤ 47.5 GB | Model is marked unhealthy and excluded from the recommendation. |
| **Single server** | Exactly one oMLX instance, runs serialized | Enforced by the harness (`m5bench doctor`). |

## 6. Metric definitions (normative)

Notation: *T* is the set of Track C trials, *P* ⊆ *T* the passed trials, and τ(t) the task of trial t.

| Card field | Definition |
|---|---|
| `pass_at_1` | Mean over tasks of the per-task pass fraction: (1/\|tasks\|) Σₖ \|{t ∈ P : τ(t)=k}\| / \|{t ∈ T : τ(t)=k}\|. Equals the plain pass rate when there is one trial per task. |
| `tasks_passed` / `tasks_total` | Number of tasks whose per-task pass fraction is ≥ 0.5, over the number of distinct tasks. |
| `blocker_pass_rate` | \|{t : blockers_passed}\| / \|T\| |
| `reverse_test_pass_rate` | Over trials with a non-null `reverse_test_pass` only. `null` when no trial applies. |
| `first_try_pass_rate` | \|{t : first_try_pass}\| / \|T\| |
| `schema_violation_rate` | Σ `schema_error_count` / Σ tool-call attempts (per-turn `tool_calls_count + schema_errors`). Falls back to `turns_used` when there is no turn telemetry. |
| `median_tokens_to_solution` | Median `total_completion_tokens` over *P* (0 if *P* = ∅) |
| `solved_tasks_per_hour` | \|P\| / (Σ_T `wall_s` / 3600). 0 when there is no wall time. |
| `quality_per_gb` | 100 · `pass_at_1` / `peak_wired_gb` (Pass@1 percentage points per GB). 0 when no wired memory is recorded. |
| `failure_taxonomy` | Counts per class over *T*: `none`, `execution`, `coherence`, `verification`, `infrastructure` |
| `max_subagents_no_purge` | Largest N such that **every** measured N′ ≤ N at the spec's hot-cache size was `all_ok` with 0 hot evictions, 0 swap and 0 panics. The envelope is monotone: a purge at N=4 caps it at the previous N, even if N=6 happened to be clean. |
| `max_subagents_no_purge_8gb` | The same, restricted to `8GB` hot-cache points. `null` if none were measured. |
| `max_healthy_ctx_tokens` / `healthy_ctx_label` | Deepest Track B step reached before the first step that is not ok, exceeds 47.5 GB wired, swaps, panics, or reports critical memory pressure |
| `cold_ttft_64k_s`, `prefill_64k_tps` | From the Track B step nearest 65,536 tokens (within ±10 %). Otherwise `null`. |
| `warm_ttft_p50_s` | Median of Track C `ttft_p50_s`. Fallbacks: Track A Turn-2 p50 at the smallest N, then Track B median warm TTFT. |
| `decode_tps_median` | Median of Track C `decode_tps_median`. Fallbacks: Track A per-agent decode at the smallest N, then Track B median warm decode. |
| `kv_prefix_cache_hit_pct` | 100 · Σ cached / Σ prompt tokens over Track C. Fallbacks: Track A mean Turn-2 cached fraction, then Track B mean warm cached fraction. |
| `decode_retention_max_ctx_pct` | `decode_retention_vs_64k` at the max healthy depth, as a percentage |
| `peak_wired_gb` | Maximum over all points and trials of all tracks |
| `swap_mb_total`, `panics_total` | Sum of positive swap deltas, and sum of panic deltas, over all tracks |
| `resident_weights_gb` | Explicit `resident_weights_gb` key in the model TOML, otherwise parsed from `notes` (“~30.8 GB resident”), otherwise the smallest observed N=1 / Track B wired footprint |

### 6.1 Leaderboard ordering and recommendation

Models are ranked by Pass@1 (descending), then warm TTFT p50 (ascending), decode tok/s (descending) and peak wired GB (ascending). Models without Track C rank after fully evaluated ones.

The **Recommended Config on M5 Pro 64 GB** is the highest-ranked model that satisfies every §5 invariant. Its hot-cache size is set to `8GB` only when that yields strictly more purge-free subagents and stays under the 47.5 GB threshold. If no model has Track C yet, the recommendation is marked *provisional*. If no model is healthy, no recommendation is made.

### 6.2 Verdict

Quality tiers: **Strong** (Pass@1 ≥ 70 %), **Capable** (≥ 50 %), **Limited** (≥ 30 %), **Weak** (< 30 %). Each tier is combined with the health status and the operating envelope (purge-free subagents and healthy context). Cards missing Track C are labelled **PARTIAL**.

## 7. Model onboarding (benchmarking a new release)

1. **Copy the template:**
   ```bash
   cp models/TEMPLATE.toml models/<new-model-id>.toml
   ```
2. **Fill in the `[model]` table.** `id` must equal the file stem and becomes the results directory name. Set `repo_id`, `model_path`, `quant`, `bits_per_weight`, `backbone_bpw` and `architecture`. Set the runtime switches (`mtp_enabled`, `mtp_fixed_depth`, `qwen4_ple_ssd_offload`, `a8_prefill_enabled`, `turboquant_kv_enabled`) and the vendor-recommended sampling values. Optionally add `resident_weights_gb = <float>`. Otherwise put “~XX.X GB resident” in `notes` so the card reports it exactly.
3. **Keep the cache and guard defaults** (`hot_cache_max_size = "2GB"`, `paged_ssd_cache_max_size = "40GB"`, `memory_guard_gb = 46`) unless the model's resident weights exceed about 38 GB. In that case, lower the guard so it stays below the 47.5 GB threshold.
4. **Pre-flight:** `m5bench doctor --model models/<id>.toml`. This checks the model path, the single-server constraint, free memory, swap baseline and the hardware snapshot.
5. **Run all tracks:** `m5bench run --model models/<id>.toml`. Results are written under `results/<id>/`.
6. **Report:** `m5bench report`. This regenerates every card, the leaderboard, the charts and `REPORT.html` across all models.
7. **Gate publication:** the card's *Memory, Swap & Panic Health* table must be all PASS, and the failure taxonomy must contain no `infrastructure` failures (re-run those trials).

## 8. Reproducibility checklist

- One model per server process; no other GPU workloads; machine on AC power; Low Power Mode off.
- Hardware snapshot (`results/hardware/*.json`) captured at run time: chip, memory, macOS build, oMLX version.
- Sampling parameters and reasoning effort taken verbatim from the model TOML and copied into the card's Provenance table.
- Raw per-turn telemetry is kept in `agentic.json` (`turns[]`) so every aggregate can be recomputed.
