# M5-Bench v2.0.0: Quantization Fidelity, Multi-Turn Agentic Coding, and Joint Concurrency × Context Envelopes on Apple Silicon

**Author:** Yash Patel (with autonomous instrumentation & auditing via Antigravity / M5-Bench Harness `v2.0.0`)  
**Repository:** `github.com/yash0530/M5-Bench` · **Release:** `v2.0.0` · **Date:** December 6, 2026

---

## Abstract

Standard local LLM evaluations measure single-turn accuracy or isolated token generation speed while ignoring the coupled physical constraints that govern real-world local coding agents: (i) multi-subagent prompt-prefix sharing vs. hot-cache eviction thrashing and NVMe SSD KV spillover, (ii) long-context wired GPU memory growth against macOS Metal allocation caps, (iii) pure quantization logit divergence vs. multi-turn tool-feedback error correction under fixed deadlines, and (iv) post-hoc patch scope, regression, and reverse-classical test discipline. We present **M5-Bench v2.0.0**, an open-source, Harbor-compatible native macOS benchmarking suite uniting Terminal-Bench 2.0 sandboxing and failure taxonomy, FrontierCode 2.0 blocking scope/reverse-test rubrics, and white-box `oMLX` runtime telemetry across **five serialized tracks**: **Track A** (subagent concurrency & `2GB`/`8GB` hot-cache purge), **Track B** (healthy context envelope under `52.0 GiB` Metal cap), **Track Q** (`40` deterministic greedy exact-match prompts + `20` logit-probe KL divergence evaluations), **Track C** (`40` original offline agentic coding tasks across `10` categories × `2` trials = `320` total trials), and **Track D** (2D Burst vs. Staggered `N=8` independent SSD-spill operating envelope).

Evaluating four `oQe` mixed-precision quantizations of **Qwen4-35B-A3B** (`oQ4e-mtp`, `oQ5e-mtp`, `oQ6e-mtp`, `oQ8e-mtp`, `4.958–8.736 bpw` with `20.5B` N-gram PLE SSD-offloaded and depth-2 MTP) on an **Apple M5 Pro (`Mac17,8`, `64.0 GB` unified memory, `52.0 GiB` / `53,248 MiB` Metal wired cap, `macOS 27.2.1`)** with **`0` kernel panics** and **`PARITY: OK (0 errors, 36 warnings)`** reveals four central findings:

1. **Removing `v1.0.0`'s latency-confounded ceilings pushes `oQ4e` to `76.25%` (`61/80`) on an even harder 40-task suite:** In `v1.0.0` (`300s` timeout, `16,384` tokens/turn, `xhigh` reasoning), **`40/42` (`95.2%`)** of failures were timeouts, max-turn exhaustion, or turn-truncation crashes rather than logic bugs. Expanding `v2.0.0` to `900s` / `40` turns / `24,576` tokens per turn at `reasoning_effort=high` with automatic length-truncation recovery eliminates `coherence` collapses (`15–20%` → `0.0–1.2%`) and reveals a flat quality plateau across `4–6` bits: **`oQ4e` (`76.25%`, `61/80`, `36/40` any-of-2)**, **`oQ6e` (`76.25%`, `61/80`, `67.5%` `Pass^2`)**, and **`oQ5e` (`75.00%`, `60/80`, `36/40` any-of-2)** all outperform **`oQ8e` (`66.25%`, `53/80`)**.
2. **Track Q uncovers the true 4-bit → 5-bit KL knee, while mixed-precision `oQe` + multi-turn feedback compensates in coding:** Zero-noise greedy accuracy stays `95.0%–97.5%` (`38/40` on `oQ4e`/`oQ6e`, `39/40` on `oQ5e`/`oQ8e`), while logit KL divergence against `oQ8e` exhibits a sharp knee from `oQ4e` (`0.32120 nats`, `90.0%` Top-1) → `oQ5e` (`0.09268 nats`, `95.0%` Top-1) → `oQ6e` (`0.04602 nats`, `100.0%` Top-1). Yet `oQ4e`'s mixed-precision schedule (`753` per-tensor overrides keeping GDN linear-attention, shared experts, and MTP weights at higher precision) paired with iterative test-runner feedback achieves identical Pass@1 (`76.25%`) to `oQ6e`, while `oQ5e` delivers the fastest median solve time (`154.5 s` vs. `186.7 s`) and `14.6%` fewer completion tokens per solution (`12,623` vs. `14,784`).
3. **`52.0 GiB` Metal cap (`49.0 GB` guard) unlocks `256K` context for `oQ6e` alongside `oQ5e` (`256K`) and `oQ4e` (`300K`):** With `iogpu.wired_limit_mb=53248`, `oQ4e` reaches **`300K`** (`300,426` tokens @ `44.23 GB` wired), `oQ5e` reaches **`256K`** (`256,367` tokens @ `43.38 GB`), `oQ6e` advances from `200K` (`v1.0.0`) to **`256K`** (`256,367` tokens @ `48.09 GB`, `soft` pressure, `0 MB` swap), and `oQ8e` remains pinned at **`64K`** (`76,062` tokens @ `46.19 GB`).
4. **Track D proves `oQ4e` dominates the joint `N × Context` and staggered SSD-spill envelope:** Under shared-prefix burst load (`8GB` hot + `80GB` SSD cache), `oQ4e` completes `N=2` through **`256K`** (`4/4`, `44.73 GB`), `N=4` through **`128K`** (`8/8`, `44.62 GB`), and `N=8` through **`64K`** (`16/16`, `42.72 GB`). Under **`8` independent turn-taking sessions** (`staggered:indep`, zero shared prefix), `oQ4e` (`M=1` & `M=2`) and `oQ5e` (`M=2`) sustain **`8 × 64K`** (`16/16` requests, `100.0%` Round-2 SSD reload caching in **`1.81–3.99 s`** TTFT p50 with `0.0 MB` swap).

---

## 1. Introduction & What Changed in `v2.0.0`

Local coding agents (Claude Code, Hermes Agent, multi-agent orchestrators) couple quantization bitwidth, parallel subagent KV cache residency, deep-context wired GPU memory, and thinking-budget latency:

- **Prefix-sharing vs. independent-session spillover:** Parallel subagents reading the same repository deduplicate shared prefix blocks in RAM/SSD (`Track A`), whereas `8` independent turn-taking agent sessions (`Track D` staggered regime) overflow an `8 GB` RAM hot cache and must spill/reload KV blocks via NVMe SSD without tripping swap or `hard` memory pressure.
- **`v1.0.0` → `v2.0.0` Harness & Suite Upgrades:** `v1.0.0` evaluated `20` tasks (`5` categories, `1` trial) with `300 s` deadlines, `16,384` max tokens/turn, and `xhigh` reasoning, causing `95.2%` (`40/42`) of failures to come from wall-clock/truncation exhaustion rather than reasoning errors. **`M5-Bench v2.0.0`** fixes that confounder and deepens the evaluation across five dimensions:
  1. **Doubled Task Suite (`40` tasks across `10` categories × `2` trials = `320` trials):** Added `20` hard tasks across `algo_precision` (`O(n log n)` sweep-lines, Bellman-Ford negative cycles, Decimal orderbook, Thompson NFA), `concurrency_races` (lock-ordering deadlock, async singleflight, token-bucket clock skew, actor backpressure), `multi_hop_synthesis` (cross-spec IAM/FX/flag/fencing engines), `security_hardening` (JWT alg confusion, zip-slip, SSRF IPv4-mapped IPv6, SQLite sanitizer), and `spec_synthesis` (cron+`zoneinfo` DST, LSM-tree WAL/compaction, RFC 9111 HTTP cache, LWW+RGA CRDT). Every task satisfies `Oracle = 1.00, Nop = 0.00` (`pytest`: `97/97` passing).
  2. **Fair Agentic Execution Envelope (`m5bench/tracks/agentic.py`):** `reasoning_effort = high`, `timeout = 900 s`, `max_turns = 40`, `max_tokens_per_turn = 24,576`, automatic length-truncation recovery nudges (aborting only after `3` consecutive truncations), multi-trial `Pass@1` with `95%` bootstrap CIs, `Pass^k` consistency, `Pass@k` (any-of-`k`), and pressure-aware swap gating (`8 MB` floor at `<45 GB` wired, `512 MB` hard abort).
  3. **Track Q (`m5bench/tracks/fidelity.py`):** Isolates pure quantization fidelity with `40` zero-temperature (`T=0.0`, `seed=42`) exact-match prompts (`code`, `math`, `multihop`, `schema`) and `20` logit-probe prefixes measuring `D_KL(P_oQ8e || Q_quant)`, Top-1 agreement, and Mean NLL.
  4. **Track D (`m5bench/tracks/envelope.py`):** Joint `Burst (N ∈ {2,4,8} × {32K..256K})` and `Staggered (N=8 independent sessions, M ∈ {1,2} × {32K..256K})` SSD-spillover matrix under `8 GB` hot cache + `80 GB` SSD cache.
  5. **Dynamic `52.0 GiB` Metal Cap Awareness (`m5bench/hardware.py`):** Auto-detects `sysctl iogpu.wired_limit_mb = 53248` (`52.0 GiB`), setting `healthy_wired_gb = 49.0 GB` (preserving a `3.0 GiB` cushion).

---

## 2. System Under Test & Experimental Methodology

### 2.1 Hardware, OS, and Runtime Stack

All runs executed serially—never more than one `oMLX` process active—under `caffeinate -is`:

| Component | Measured Specification (`results/hardware.json`) |
|---|---|
| SoC / Machine | **Apple M5 Pro** (`Mac17,8`), `18` CPU cores (`6` performance + `12` efficiency) |
| Unified Memory | **`64.0 GB`** (`68,719,476,736` bytes) |
| Metal Wired Cap | **`53,248 MiB` (`52.0 GiB`)** (`sysctl iogpu.wired_limit_mb`), `49.0 GB` healthy threshold |
| Operating System | **`macOS 27.2.1`** (Build `26B131`), AC Power |
| Inference Engine | **`oMLX` (`omlx-cli`)** with `--no-hf-cache`, `memory_guard_gb = 46`, `hot_cache_write_through = true`, `80GB` SSD cache in Track D (`40GB` in Tracks A/B/C) |

### 2.2 Evaluated Quantizations (`Qwen4-35B-A3B` Family)

All four models share the **Qwen4 MoE 35B-A3B + 20.5B N-gram PLE (SSD-offloaded) + 2B depth-2 MTP** architecture (`a8_prefill_enabled = true`, `turboquant_kv_enabled = false`, `T = 1.0`, `top_p = 0.95`, `top_k = 20`, `preserve_thinking = true`):

| Model ID | Quantization | Total BPW | Backbone BPW | Resident Weights | Note |
|---|---|---:|---:|---:|---|
| `qwen4-35b-a3b-oq4e` | `oQ4e-mtp` | `4.958` | `4.797` | `22.40 GB` | `753` per-tensor overrides keeping GDN/shared/MTP layers at higher precision |
| `qwen4-35b-a3b-oq5e` | `oQ5e-mtp` | `5.893` | `5.706` | `26.50 GB` | `5`-bit mixed precision |
| `qwen4-35b-a3b-oq6e` | `oQ6e-mtp` | `6.859` | `6.665` | `30.80 GB` | `6`-bit mixed precision |
| `qwen4-35b-a3b-oq8e` | `oQ8e-mtp` | `8.736` | `8.495` | `39.00 GB` | `8`-bit reference ceiling |

---

## 3. Master Leaderboard & Cross-Track Summary

![Quality vs Memory Pareto Frontier](results/charts/pareto_quality_vs_memory.png)

| # | Model | Pass@1 (`80` trials) | 95% Bootstrap CI | Tasks (Any-of-2) | `Pass^2` | Greedy Q | KL vs `oQ8e` | Warm TTFT p50 | Decode (tok/s) | Peak Wired | Max Subagents (`2G`/`8G`) | Healthy Ctx (`52 GiB`) | Quality / GB | Health |
|---:|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|
| **1** | **`oQ4e-mtp`** | **`76.2%`** (`61/80`) | `[65.0%, 86.2%]` | **`36/40`** (`90.0%`) | `62.5%` | `95.0%` (`38/40`) | `0.3212` | **`0.48 s`** | **`91.6`** | `44.73 GB` | `6` / **`8`** | **`300K`** | **`1.705`** | **OK** |
| **2** | **`oQ6e-mtp`** | **`76.2%`** (`61/80`) | `[63.7%, 87.5%]` | `34/40` (`85.0%`) | **`67.5%`** | `95.0%` (`38/40`) | **`0.0460`** | `0.55 s` | `84.3` | `48.09 GB` | `6` / `6` | `256K` | `1.586` | **OK** |
| **3** | **`oQ5e-mtp`** | `75.0%` (`60/80`) | `[63.7%, 85.0%]` | **`36/40`** (`90.0%`) | `60.0%` | **`97.5%`** (`39/40`) | `0.0927` | `0.52 s` | `87.9` | **`44.19 GB`** | `6` / **`8`** | `256K` | `1.697` | **OK** |
| **4** | **`oQ8e-mtp`** | `66.2%` (`53/80`) | `[53.8%, 78.8%]` | `31/40` (`77.5%`) | `55.0%` | **`97.5%`** (`39/40`) | `0.0000` | `0.60 s` | `76.2` | `48.05 GB` | `1` / `1` | `64K` | `1.379` | **OK** |

*(All 4 arms passed `m5bench validate` with `PARITY: OK (0 errors, 36 warnings)` and `0` kernel panics. `oQ4e` recorded one benign OS background swap tick of `47.12 MB` during an agentic trial at `27.2 GB` wired / `normal` pressure; `oQ5e`/`oQ6e`/`oQ8e` recorded `0.0 MB` swap across Tracks A, B, Q, and C.)*

---

## 4. Track Q: Quantization Fidelity, KL Knee & Multi-Turn Compensation

![Track Q & Pass^k Reliability](results/charts/quant_fidelity_and_reliability.png)

Track Q isolates weight-quantization information loss at `T = 0.0` (`seed = 42`) without sampling noise or task-deadline timeouts:

| Model | Exact Match (`n=40`) | Code (`10`) | Math (`10`) | Multihop (`10`) | Schema (`10`) | KL vs `oQ8e` ↓ | Top-1 Agree ↑ | Mean NLL ↓ | Peak Wired |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`oQ8e-mtp`** | **`39/40` (`97.5%`)** | `100%` | **`90%`** | `100%` | `100%` | `0.00000` | **`100.0%`** | **`0.07515`** | `43.42 GB` |
| **`oQ6e-mtp`** | `38/40` (`95.0%`) | `100%` | `80%` | `100%` | `100%` | **`0.04602`** | **`100.0%`** | `0.11224` | `35.90 GB` |
| **`oQ5e-mtp`** | **`39/40` (`97.5%`)** | `100%` | **`90%`** | `100%` | `100%` | `0.09268` | `95.0%` | `0.15067` | `31.62 GB` |
| **`oQ4e-mtp`** | `38/40` (`95.0%`) | `100%` | `80%` | `100%` | `100%` | `0.32120` | `90.0%` | `0.51272` | **`27.90 GB`** |

**Why does `oQ4e` match `oQ6e` in Track C (`76.25%`) despite a `7×` higher KL (`0.3212` vs. `0.0460`)?**
1. **The 4-bit → 5-bit KL knee is concentrated in non-code/borderline logits:** Next-token KL drops sharply from `0.3212` (`oQ4e`) → `0.0927` (`oQ5e`, `3.47×` lower) → `0.0460` (`oQ6e`), and `oQ4e` misses 1 extra single-shot math prompt (`80%` vs `90%`). On deterministic `code`, `multihop`, and `schema` probes, `oQ4e` already scores `100%`.
2. **Mixed-precision `oQe` preservation + agentic test feedback:** `oQ4e` retains `753` sensitive tensor overrides (GDN linear attention projections, shared experts, and MTP layers) at higher precision. In multi-turn coding, running `pytest` in the sandbox catches minor token slips on the next turn (`90.0%` Any-of-2 on `oQ4e`), trading `+17.1%` more completion tokens (`14,784` vs. `12,623` median on `oQ5e`) for equivalent final Pass@1.
3. **`oQ5e` is the token-efficiency sweet spot:** With `3.47×` lower KL than `oQ4e`, `oQ5e` solves tasks in the shortest median wall time (**`154.5 s`** vs. `186.7 s` `oQ4e` / `187.8 s` `oQ6e`) and **`10.87` solved tasks/hr** (`14.6%` fewer tokens than `oQ4e`), while **`oQ6e`** posts the highest single-trial-to-trial repeatability (**`Pass^2 = 67.5%`**, `27/40` solved on both attempts).

---

## 5. Track C: 40-Task Agentic Coding & Failure Taxonomy

![Track C: Agentic Failure Taxonomy](results/charts/agentic_failure_taxonomy.png)

Across **`320` agentic trials** (`40` tasks × `2` trials × `4` quants, `reasoning_effort = high`, `900 s` timeout, `40` turns, `24,576` max tokens/turn, length-truncation recovery):

| Model | Pass@1 | `Pass^2` | Any-of-2 | Blockers | Reverse | First-Try | Schema Viol. | Med Solve Wall | Med Compl. Tok | Solved / Hr | Failures (`Exec` / `Coher` / `Verify` / `Infra`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **`oQ4e`** | **`76.2%`** (`61/80`) | `62.5%` | **`90.0%`** | `77.5%` | `74.6%` | **`67.5%`** | `1.15%` | `186.7 s` | `14,784` | `9.95` | **`5`** / **`0`** / `14` / `0` |
| **`oQ6e`** | **`76.2%`** (`61/80`) | **`67.5%`** | `85.0%` | **`78.8%`** | `76.4%` | `66.2%` | **`0.96%`** | `187.8 s` | `14,019` | `10.01` | **`5`** / **`0`** / `14` / `0` |
| **`oQ5e`** | `75.0%` (`60/80`) | `60.0%` | **`90.0%`** | `77.5%` | **`78.2%`** | `62.5%` | `1.11%` | **`154.5 s`** | `12,623` | **`10.87`** | `8` / `1` / **`11`** / `0` |
| **`oQ8e`** | `66.2%` (`53/80`) | `55.0%` | `77.5%` | `68.8%` | `69.6%` | `58.8%` | `1.45%` | `164.1 s` | **`11,700`** | `8.42` | `8` / **`0`** / `19` / `0` |

### Per-Category Pass Rates (`n=8` trials / category)

| Category | `oQ4e` | `oQ5e` | `oQ6e` | `oQ8e` |
|---|---:|---:|---:|---:|
| `patch_scope` | **`8/8` (`100%`)** | `7/8` (`87.5%`) | **`8/8` (`100%`)** | **`8/8` (`100%`)** |
| `tool_restraint` | `6/8` (`75.0%`) | **`8/8` (`100%`)** | **`8/8` (`100%`)** | **`8/8` (`100%`)** |
| `terminal_ops` | `7/8` (`87.5%`) | `7/8` (`87.5%`) | **`8/8` (`100%`)** | **`8/8` (`100%`)** |
| `bugfix_reverse` | **`7/8` (`87.5%`)** | `5/8` (`62.5%`) | `6/8` (`75.0%`) | `6/8` (`75.0%`) |
| `long_context_debug` | `6/8` (`75.0%`) | **`7/8` (`87.5%`)** | **`7/8` (`87.5%`)** | `5/8` (`62.5%`) |
| `concurrency_races` | `6/8` (`75.0%`) | **`7/8` (`87.5%`)** | `6/8` (`75.0%`) | `6/8` (`75.0%`) |
| `multi_hop_synthesis` | `6/8` (`75.0%`) | `6/8` (`75.0%`) | `6/8` (`75.0%`) | `6/8` (`75.0%`) |
| `security_hardening` | `6/8` (`75.0%`) | `4/8` (`50.0%`) | **`7/8` (`87.5%`)** | `4/8` (`50.0%`) |
| `algo_precision` | `5/8` (`62.5%`) | **`6/8` (`75.0%`)** | `4/8` (`50.0%`) | `0/8` (`0.0%`) |
| `spec_synthesis` | **`4/8` (`50.0%`)** | `3/8` (`37.5%`) | `1/8` (`12.5%`) | `2/8` (`25.0%`) |

**Why `oQ8e` trails by `10` percentage points (`66.2%` vs. `76.2%`):** Notice that `oQ8e` scores `0/8` on `algo_precision` (missing edge cases/complexity bounds in sweep-lines, negative cycles, orderbooks, and Thompson NFA) and `2/8` on `spec_synthesis` while burning `46.52 GB` wired RAM during agentic sessions and decoding `16.8%` slower than `oQ4e` (`76.2` vs. `91.6 tok/s`, median all-trial wall `242.7 s` vs. `218.4 s`). Meanwhile, **`spec_synthesis`** (`12.5%–50.0%`) and **`algo_precision`** (`0.0%–75.0%`) serve as the highest-discrimination categories for future model generations.

---

## 6. Track A & Track B (`52.0 GiB` Metal Cap): Concurrency & Context Ceilings

![Track A: Concurrency & Cache-Purge Envelope](results/charts/concurrency_cache_purge.png)

![Track B: Context Health Envelope](results/charts/context_health_envelope.png)

### 6.1 Track A: `2GB` vs. `8GB` Hot-Cache Ablation

Sharing a `19,473`-token repository prefix across `N = 1..8` parallel coding subagents drives hot-cache usage to `2.44–2.45 GB` at `N=8`, causing `8` (`oQ4e`), `5` (`oQ5e`), and `6` (`oQ6e`) evictions under a `2GB` cache. Raising `--hot-cache-max-size 8GB` reduces evictions to **`0`** across every run, yielding **`8` purge-free concurrent subagents** on `oQ4e` (`37.50 GB`, `98.4%` Turn-2 hit, `2.74 s` TTFT p50, `78.8 tok/s` agg decode) and `oQ5e` (`40.62 GB`), while non-deduplicated batch GPU KV caps `oQ6e` at **`6`** (`soft` pressure @ `N=8`, `43.15 GB`) and `oQ8e` at **`1`** (`soft` @ `N=2` `44.75 GB`, `hard` @ `N=4` `47.88 GB`).

### 6.2 Track B: Single-Session Context Under `52.0 GiB` (`49.0 GB` Guard)

Every model achieved **`3/3` (100%) literal needle recall** at every executed depth with `0.0 MB` swap and `0` panics:

| Model | Max Healthy Ctx (`52 GiB`) | Actual Tokens | Cold TTFT (`64K` / Max) | Cold Prefill (`64K` / Max) | Warm Decode (`64K` / Max) | Retention @ Max | Wired @ Max | Stop Trigger |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| **`oQ4e`** | **`300K`** | `300,426` | `26.89 s` / `133.74 s` | `2,828.9` / `2,246.3` tok/s | `56.69` / `22.55` tok/s | `39.78%` | `44.23 GB` (`normal`) | `358K` (`projected_wired_gb=49.29`) |
| **`oQ5e`** | **`256K`** | `256,367` | `30.62 s` / `121.86 s` | `2,483.8` / `2,103.9` tok/s | `52.32` / `25.95` tok/s | `49.60%` | `43.38 GB` (`normal`) | `300K` (`hard_stop=49.38 >= 49.00 GB`) |
| **`oQ6e`** | **`256K`** | `256,367` | `30.09 s` / `128.64 s` | `2,528.0` / `1,992.8` tok/s | `53.22` / `24.80` tok/s | `46.59%` | `48.09 GB` (`soft`) | `300K` (`projected_wired_gb=50.92`) |
| **`oQ8e`** | **`64K`** | `76,062` | `31.09 s` / `31.09 s` | `2,446.5` / `2,446.5` tok/s | `49.70` / `49.70` tok/s | `100.0%` | `46.19 GB` (`soft`) | `128K` (`projected_wired_gb=50.08`) |

Raising `iogpu.wired_limit_mb` from `51,200 MiB` (`50.0 GiB`) to **`53,248 MiB` (`52.0 GiB`)** directly unlocks **`256K`** healthy operation on `oQ6e` (`48.09 GB` wired, `0 MB` swap) and keeps `oQ4e` at `300K` with `4.77 GB` of wired margin below the `49.0 GB` guard.

---

## 7. Track D: Joint Subagent × Context Envelope & Staggered SSD Spillover

![Track D: Joint Subagent x Context Envelope](results/charts/joint_subagent_context_envelope.png)

Real multi-agent orchestrators rarely sit on Track A (`N` agents × `20K` shared prefix) or Track B (`1` agent × `256K`) alone. **Track D** stresses two realistic operating regimes under an `8 GB` RAM hot cache + `80 GB` NVMe SSD KV cache:

1. **Sweep 1 — Burst (`shared` prefix, `N = M ∈ {2, 4, 8}`, `32K → 256K`):**
   - **`oQ4e`** sustains `4/4` @ `N2:256K` (`throttled`, `44.73 GB`, R2 TTFT `5.27 s`, `100.0%` cached), `8/8` @ `N4:128K` (`throttled`, `44.62 GB`, R2 TTFT `5.90 s`), and **`16/16` @ `N8:64K`** (`throttled`, `42.72 GB`, R2 TTFT `8.10 s`, `95.4%` cached).
   - **`oQ5e`** and **`oQ6e`** sustain `N2:128K` (`4/4`) and `N4:128K` (`8/8`), but both reject `N8` immediately at `32K` (`0/16`, `pressure_level_hard`).
   - **`oQ8e`** only passes `N2:64K` (`4/4`) and `N4:32K` (`8/8`), hitting `hard_stop_wired_gb` (`51.56 GB`) at `N2:128K`.
2. **Sweep 2 — Staggered SSD Spillover (`8` independent sessions, zero shared prefix, `M ∈ {1, 2}` in-flight):**
   - Because `8` independent `64K` sessions exceed the `8 GB` RAM hot cache, `oMLX` spills inactive sessions to NVMe SSD (`173–244` hot evictions, `142` SSD loads, `149–157` SSD saves) and reloads them in Round 2 with **`99.9%–100.0%` cache hit rates**:
   - **`oQ4e`** completes **`8 × 32K`** (`ssd_spill`, `0` throttle) and **`8 × 64K`** (`throttled`, `16/16`) at both `M=1` (**`1.81 s`** R2 TTFT p50, `37.68 GB`, `0 MB` swap) and `M=2` (**`3.99 s`** R2 TTFT p50, `40.19 GB`, `0 MB` swap), before hitting boundary rejection/swap at `128K`.
   - **`oQ5e`** completes `M=1:32K` (`16/16`, `1.02 s`), hits `hard` rejection on `M=1:64K` (`8/16`), yet completes **`M=2:64K`** (`16/16`, `3.29 s` R2 TTFT p50, `43.24 GB`, `0 MB` swap).
   - **`oQ6e`** completes **`8 × 32K`** at `M=1` (`0.73 s`) and `M=2` (`1.85 s`), rejecting `64K` (`8/16`, `12/16`).
   - **`oQ8e`** fails even `8 × 32K` staggered (`11/16` `rejected` at `M=1`, `1/16` `unsafe` @ `52.78 GB` at `M=2`).

---

## 8. Daily-Driver Trade-offs & Recommendations on 64 GB Apple Silicon

- **Overall #1 Daily Driver — `qwen4-35b-a3b-oq4e` (`oQ4e-mtp`):** Recommended default in `results/LEADERBOARD.md`. Ties #1 Pass@1 (**`76.25%`**, `36/40` any-of-2), fastest decode (**`91.6 tok/s`**) and warm TTFT (**`0.48 s`**), highest Quality/GB (**`1.705`**), deepest healthy context (**`300K`**), and the **only** quant supporting `8` burst subagents at `64K` and `8` independent staggered `64K` sessions cleanly at `M=1` and `M=2`. Configure `--hot-cache-max-size 8GB`, `--paged-ssd-cache-max-size 80GB`, `memory_guard_gb = 46`, and keep single-session context `<= 256K` for optimal decode speed (`33.9 tok/s` vs. `22.6 tok/s` at `300K`).
- **Leanest Footprint / Fastest-Solve Alternative — `qwen4-35b-a3b-oq5e` (`oQ5e-mtp`):** Lowest peak wired across healthy runs (**`44.19 GB`**), `3.47×` lower KL (`0.0927`) and `97.5%` Track Q exact match, fastest median solve wall (**`154.5 s`**) and **`10.87` tasks/hr**, `256K` healthy context, `8` clean subagents (`Track A @ 8GB`), and clean `8 × 64K` staggered SSD spillover (`M=2`). Ideal if you prioritize `5`-bit logit fidelity and token efficiency while capping parallel burst agents at `<= 4`.
- **Highest Consistency (`Pass^2`) — `qwen4-35b-a3b-oq6e` (`oQ6e-mtp`):** Highest `Pass^2` (**`67.5%`**, `27/40` solved on both attempts), lowest KL among `<=6`-bit quants (`0.0460`, `100%` Top-1), and `256K` healthy context under `52 GiB` (`48.09 GB`), at the cost of `48.09 GB` peak wired headroom and `32K` staggered `N=8` SSD limit.
- **`oQ8e-mtp` (`8.736 bpw`):** On `64 GB` UMA, `39.00 GB` resident weights leave insufficient KV headroom (`64K` context, `1` clean subagent, `0/8` on `algo_precision`), making `oQ4e`/`oQ5e`/`oQ6e` strictly superior on 64 GB hardware.

---

## 9. Reproducibility

All task definitions (`40` tasks), Harbor sandboxes, FrontierCode verifiers, `oMLX` telemetry collectors, raw result JSONs, model cards, `6` charts, and `REPORT.html` are versioned at tag **`v2.0.0`**:

```bash
git clone https://github.com/yash0530/M5-Bench.git && cd M5-Bench
python3.12 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/pytest -v
.venv/bin/m5bench doctor --model models/qwen4-35b-a3b-oq4e.toml
.venv/bin/m5bench run --model models/qwen4-35b-a3b-oq4e.toml --reasoning-effort high --timeout-override 900 --max-turns-override 40 --trials 2 --resume
.venv/bin/m5bench validate --results results --models qwen4-35b-a3b-oq4e,qwen4-35b-a3b-oq5e,qwen4-35b-a3b-oq6e,qwen4-35b-a3b-oq8e
.venv/bin/m5bench report --models-dir models --results-dir results
```
