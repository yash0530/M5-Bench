# M5-Bench: Co-Benchmarking Quantized Agentic Coding Quality, Multi-Subagent Prefix Cache Behavior, and Unified-Memory Safety on Apple Silicon

**Author:** Yash Patel (with autonomous instrumentation & auditing via Antigravity / M5-Bench Harness `v1.0.0`)  
**Repository:** `github.com/yash0530/M5-Bench` · **Release:** `v1.0.0` · **Date:** December 4, 2026

---

## Abstract

Standard local LLM evaluations measure single-turn accuracy or isolated token generation speed while ignoring the coupled physical constraints that govern real-world local coding agents: (i) multi-subagent prompt-prefix sharing vs. hot-cache eviction thrashing, (ii) long-context wired GPU memory growth against macOS Metal allocation caps, (iii) reasoning-budget latency tails under fixed wall-clock/turn budgets, and (iv) post-hoc patch scope and regression discipline. We introduce **M5-Bench**, an open-source, Harbor-compatible native macOS benchmarking suite uniting Terminal-Bench 2.0 sandboxing and failure taxonomy, FrontierCode 2.0 blocking scope/reverse-test rubrics, and white-box `oMLX` runtime telemetry across three serialized tracks (**Track A:** subagent concurrency & cache purge; **Track B:** healthy context envelope; **Track C:** 20 original offline agentic coding tasks across 5 categories).

Evaluating four `oQe` mixed-precision quantizations of **Qwen4-35B-A3B** (`oQ4e-mtp`, `oQ5e-mtp`, `oQ6e-mtp`, `oQ8e-mtp`, 4.958–8.736 bpw with 20.5B N-gram PLE SSD-offloaded and depth-2 MTP) on an **Apple M5 Pro (`Mac17,8`, 64.0 GB unified memory, `50.0 GiB` Metal wired cap, `macOS 27.2.1`)** reveals three practical findings:

1. **Zero quality penalty at 4-bit mixed precision (`oQ4e`), paired with higher throughput:** With single-trial `xhigh` reasoning across 20 tasks (`80` total agentic trials), `oQ4e-mtp` (**10/20, 50.0% Pass@1**, median decode **96.8 tok/s**, **0.53 s** warm TTFT) tied `oQ5e-mtp` (**10/20, 50.0%**, **90.5 tok/s**) and slightly outperformed `oQ6e-mtp` (**9/20, 45.0%**, **85.7 tok/s**) and `oQ8e-mtp` (**9/20, 45.0%**, **77.0 tok/s**). Under memory-bandwidth-bound local inference, 20.5% slower decode at 8-bit reduces usable reasoning budget within fixed task deadlines rather than improving Pass@1 (`0` swap growth and `0` kernel panics across all 4 arms).
2. **Hot-cache sizing (`2GB` → `8GB`) eliminates `N=8` eviction thrashing:** Sharing a 19,473-token repository prefix across 8 parallel subagents overflows a `2GB` RAM hot cache (`1.994–2.124 GB` vs. `2.147 GB` limit), causing **8 (`oQ4e`)**, **5 (`oQ5e`)**, and **6 (`oQ6e`)** hot-cache evictions; expanding `--hot-cache-max-size` to **`8GB`** drops hot-cache evictions to **`0`**, unlocking **8 purge-free concurrent subagents** on `oQ4e` and `oQ5e` while sustaining **98.4%** Turn-2 prefix caching. Meanwhile, `oQ6e` hits OS `soft` memory pressure at `N=8` (capping clean concurrency at `6`), and `oQ8e` hits `hard` pressure at `N=4` (capping clean concurrency at `1`).
3. **The macOS `50.0 GiB` Metal wired ceiling dictates a strict bitwidth-to-context frontier:** Under `47.5 GB` guarded sweeps, maximum healthy `3/3` needle-recall context drops monotonically from **300K** (`300,426` tokens @ `45.15 GB` wired, `oQ4e`) → **256K** (`256,367` tokens @ `43.73 GB`, `oQ5e`) → **200K** (`200,705` tokens @ `44.77 GB`, `oQ6e`) → **64K** (`76,062` tokens @ `45.28 GB`, `soft` pressure, `oQ8e`). Combined across quality, latency, context capacity, and concurrency, **`qwen4-35b-a3b-oq4e` with `hot_cache_max_size = 8GB` and `max_concurrent_requests = 8`** defines the Pareto-optimal daily coding configuration on 64 GB Apple Silicon.

---

## 1. Introduction & Motivation

Local coding agents (e.g., Claude Code, Hermes Agent, custom multi-agent orchestrators) place fundamentally different demands on unified-memory hardware than single-turn chat:

- **Prefix-sharing fan-out:** Orchestrators spawn parallel subagents sharing 15K–30K tokens of codebase/system context. While cache stores at rest deduplicate shared blocks, active GPU batch KV tensors grow linearly with concurrent request count `N`, creating a race between RAM hot-cache evictions, SSD spill traffic, Multi-Token Prediction (MTP) batch parking, and macOS kernel memory pressure.
- **Single-session deep context:** Long-horizon debugging sessions accumulate 100K–300K+ tokens of tool output and reasoning traces, pushing Metal wired allocations toward macOS's `iogpu.wired_limit_mb` cap (`51,200 MiB = 50.0 GiB` on 64 GB hosts) where crossing into swap or kernel thrashing triggers latency cliffs or WindowServer instability.
- **Latency-coupled reasoning accuracy:** Under reasoning-enabled models (`xhigh` effort), decode throughput directly constrains how many tokens of chain-of-thought and tool iterations fit inside a wall-clock timeout. A higher-bitwidth quant with lower `tok/s` can suffer *worse* end-to-end Pass@1 on fixed timeouts even if per-token perplexity is marginally lower.

Existing public suites isolate these dimensions: Terminal-Bench 2.0 evaluates agent sandboxes in cloud containers without local KV/Metal telemetry; FrontierCode 2.0 measures surgical scope discipline without concurrency or context-envelope sweeps; inference microbenchmarks (`llama-bench`, `mlx_lm.benchmark`) ignore tool-calling loops and reasoning-budget interactions. **M5-Bench** integrates all three natively on macOS (`v1.0.0`).

---

## 2. System Under Test & Experimental Methodology

### 2.1 Hardware, OS, and Runtime Stack

All measurements were collected cleanly and serialized one server process at a time under `caffeinate -is` with zero background LLM servers running:

| Component | Measured Specification (`results/hardware.json`) |
|---|---|
| SoC / Machine | **Apple M5 Pro** (`Mac17,8`), `18` CPU cores (`6` performance + `12` efficiency) |
| Unified Memory | **`64.0 GB`** (`68,719,476,736` bytes) |
| Metal Wired Cap | **`51,200 MiB` (`50.0 GiB`)** (`sysctl iogpu.wired_limit_mb`, unmodified default) |
| Healthy Guard | **`47.5 GB` wired abort threshold**, **`0 MB` swap growth**, **`0` kernel panics** |
| Operating System | **`macOS 27.2.1`** (Build `26B131`), AC Power (`80%`) |
| Inference Engine | **`oMLX` (`omlx-cli`)** with isolated `--base-path`, `--no-hf-cache`, `--paged-ssd-cache-max-size 40GB`, `memory_guard_gb = 46`, `hot_cache_write_through = true` |

### 2.2 Evaluated Quantizations (`Qwen4-35B-A3B` Family)

We evaluate all four official `oQe` mixed-precision quantizations of **Qwen4-35B-A3B** (35B total / 3B active MoE backbone + 20.5B N-gram PLE offloaded to SSD + depth-2 MTP head, `a8_prefill_enabled = true`, `turboquant_kv_enabled = false`), sharing identical sampling (`T = 1.0`, `top_p = 0.95`, `top_k = 20`, `min_p = 0.0`, `preserve_thinking = true`):

| Model ID | Quantization | Total BPW | Backbone BPW | Resident Weights (Note) | Max Wired Stop Guard |
|---|---|---:|---:|---:|---:|
| `qwen4-35b-a3b-oq4e` | `oQ4e-mtp` | `4.958` | `4.797` | `22.40 GB` | `47.5 GB` |
| `qwen4-35b-a3b-oq5e` | `oQ5e-mtp` | `5.893` | `5.706` | `26.50 GB` | `47.5 GB` |
| `qwen4-35b-a3b-oq6e` | `oQ6e-mtp` | `6.859` | `6.665` | `30.80 GB` | `47.5 GB` |
| `qwen4-35b-a3b-oq8e` | `oQ8e-mtp` | `8.736` | `8.495` | `39.00 GB` | `47.5 GB` |

### 2.3 Benchmark Tracks & Fairness Invariants

- **Track A — Subagent Concurrency & Cache Purge (`m5bench/tracks/concurrency.py`):** Purges hot and SSD caches, warms a shared deterministic `19,473`-token multi-module Python repository prefix, and runs two synchronized turns across `N ∈ {1, 2, 3, 4, 6, 8}` parallel agents (`~4K`-token per-agent task suffix, `turn1_max_tokens=384`, `turn2_max_tokens=256`, `reasoning_effort=xhigh`), ablated across `--hot-cache-sizes 2GB,8GB`. Telemetry samples `vm_stat` (`0.5 s` interval), `/admin/api/stats` deltas, `/admin/api/activity`, and `server.log` events (`Lightning MTP batch parked`, `Shrank shared hot cache under memory pressure`). A concurrency level is *clean* (`max_subagents_no_purge`) iff `all_ok`, `hot_cache_evictions == 0`, `swap_delta_mb <= 0`, `panics_delta == 0`, and `pressure_level_peak ∈ {"normal", "ok"}`.
- **Track B — Healthy Context Envelope (`m5bench/tracks/context.py`):** Purges caches and sweeps target depths `64K` (`76,062` actual tokens), `128K` (`128,573`), `200K` (`200,705`), `256K` (`256,367`), `300K` (`300,426`), `350K`, and `384K`. At each depth: a cold request measures cold prefill TTFT/throughput and 3-needle literal recall (`reasoning_effort=low`), followed by a warm prefix-cached follow-up measuring warm TTFT, `cached_tokens`, and decode retention vs. `64K`. Both preventive linear wired projection (`projected_wired_gb >= 47.5`) and live `0.5 s` polling abort requests cleanly without crossing into swap.
- **Track C — 20-Task Agentic Coding Suite (`m5bench/tracks/agentic.py`):** Evaluates a frozen minimalist tool-calling loop (`bash`, `read_file`, `write_file`, `edit_file`, `glob_grep`, `reasoning_content` preserved across turns, `max_tokens_per_turn=16,384`, `reasoning_effort=xhigh`) inside ephemeral git sandboxes whose hidden `tests/` are injected **only after agent termination** (`m5bench/verifier.py`). The 20 original offline tasks span five 4-task categories (`bugfix_reverse`, `long_context_debug` with `~18K–21K`-token multi-file codebases, `patch_scope`, `terminal_ops`, and `tool_restraint`), all validated via `.venv/bin/pytest -v` (`72/72` passing; **`20/20` `Oracle = 1.00, Nop = 0.00`**) and audited cross-arm by `m5bench validate` (**`PARITY: OK (0 errors, 0 warnings)`**).

---

## 3. Track A: Subagent Concurrency & Hot-Cache Ablation

![Track A: Concurrency & Cache-Purge Envelope](results/charts/concurrency_cache_purge.png)

### 3.1 `2GB` vs. `8GB` Hot-Cache Threshold

Across `N = 1..8` parallel coding agents sharing `19,473` prefix tokens plus unique per-agent suffixes, the working set reaches **`2.443–2.445 GB`** at `N=8`. Under the default `2GB` (`2,147,483,648` bytes) budget, hot cache saturates between `N=6` (`1.891–1.954 GB`) and `N=8` (`1.994–2.124 GB`):

| Model | Hot Cache `2GB` Max Clean `N` (`Evict @ N=8`) | Hot Cache `8GB` Max Clean `N` (`Evict @ N=8`) | `Hot Used @ N=8 (8GB)` | `oQ4e`/`oQ5e`/`oQ6e` `Agg Decode @ N=8 (8GB)` | Turn-2 Cached (`8GB`) | Peak Wired @ Max Audited `N` (`8GB`) | Limiting Bottleneck |
|---|---:|---:|---:|---:|---:|---:|---|
| **`oQ4e`** | `6` (`8` evicts) | **`8`** (`0` evicts) | `2.443 GB` | **`78.77 tok/s`** | `98.39%` | `37.50 GB` (`N=8`) | Clean through `N=8` |
| **`oQ5e`** | `6` (`5` evicts) | **`8`** (`0` evicts) | `2.445 GB` | `70.55 tok/s` | `98.39%` | `40.62 GB` (`N=8`) | Clean through `N=8` |
| **`oQ6e`** | `6` (`6` evicts) | **`6`** (`0` evicts) | `2.313 GB` | `70.56 tok/s` (`soft`) | `98.39%` | `43.15 GB` (`N=8`) | OS `soft` pressure at `N=8` |
| **`oQ8e`** | **`1`** (stops @ `N=4` `hard`) | **`1`** (stops @ `N=4` `hard`) | `1.299 GB` (`@N=4`) | `65.05 tok/s` (`@N=4`, `hard`) | `98.39%` | `47.88 GB` (`N=4`) | OS `soft` @ `N=2`, `hard` @ `N=4` |

### 3.2 Key Observations from `oMLX` Telemetry

1. **Zero-eviction scaling up to `N=8` on `oQ4e` and `oQ5e`:** Raising `--hot-cache-max-size` from `2GB` to `8GB` eliminates `100%` of hot-cache evictions (`8 → 0` on `oQ4e`, `5 → 0` on `oQ5e`, `6 → 0` on `oQ6e`) and keeps `Turn-2` prefix cache hit rates at **`98.39%–98.40%`** with `Turn-2 TTFT p50 = 2.74 s` (`oQ4e @ N=8`).
2. **Non-deduplicated GPU KV bounds `oQ6e` and `oQ8e` regardless of hot cache:** While RAM/SSD prefix caches deduplicate shared prefixes (`1.92 GB → 2.44 GB` from `N=6 → N=8`), in-flight batch KV allocations still push wired memory upward (`43.15 GB` on `oQ6e @ N=8`, triggering `soft` pressure; `44.75 GB` on `oQ8e @ N=2` `soft`, `47.88–48.05 GB` @ `N=4` `hard`). Thus, even with `8GB` hot cache, `oQ6e` drops to `N=6` clean concurrency and `oQ8e` is strictly single-agent (`N=1`) for zero-pressure operation.
3. **SSD & GDN Sidecar Health:** Across every clean run (`oQ4e`, `oQ5e`, `oQ6e`), `ssd_evictions == 0`, `ssd_write_drops == 0`, `gdn_checkpoint_walkbacks == 0`, and `mtp_parked == False` (`N=1..8` decoded cleanly with MTP enabled; peak aggregate throughput reached **`85.32 tok/s`** on `oQ4e @ N=3, 2GB` and **`83.86 tok/s`** at `N=4, 8GB`).

---

## 4. Track B: Healthy Context Envelope Under the `50 GiB` Metal Cap

![Track B: Context Health Envelope](results/charts/context_health_envelope.png)

Every model achieved **`3/3` (100%) literal needle recall** at every executed context depth, **0.0 MB swap delta**, and **0 kernel panics** — demonstrating that the ceiling on Apple Silicon UMA is set sharply by wired memory capacity and bandwidth-bound prefill/decode latency rather than recall collapse:

| Model | Healthy Ceiling | Actual Prompt Tokens @ Max Healthy | Cold TTFT @64K / @Max Healthy | Cold Prefill @64K / @Max Healthy | Warm Decode @64K / @Max Healthy | Decode Retention @Max | Wired @Max Healthy | Clean Stop Depth & Reason |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| **`oQ4e`** | **`300K`** | `300,426` | `26.05 s` / `128.07 s` | **`2,919.7`** / `2,345.8` tok/s | `64.18` / `7.90` tok/s | `12.31%` | `45.15 GB` | `350K` (`projected_wired_gb=49.86`) |
| **`oQ5e`** | **`256K`** | `256,367` | `28.49 s` / `113.72 s` | `2,670.0` / `2,254.3` tok/s | `58.87` / `32.46` tok/s | `55.14%` | `43.73 GB` | `300K` (`hard_stop_wired_gb: 47.72 >= 47.50 GB`, peak `47.92 GB`, `soft`) |
| **`oQ6e`** | **`200K`** | `200,705` | `29.10 s` / `87.28 s` | `2,613.9` / `2,299.7` tok/s | **`64.93`** / `38.60` tok/s | `59.45%` | `44.77 GB` | `256K` (`hard_stop_wired_gb: 48.08 >= 47.50 GB`, `soft`) |
| **`oQ8e`** | **`64K`** | `76,062` | `29.77 s` / `29.77 s` | `2,554.8` / `2,554.8` tok/s | `63.07` / `63.07` tok/s | `100.0%` | `45.28 GB` (`soft`) | `128K` (`projected_wired_gb=48.60`) |

### Architectural Takeaways from Track B

- **One bit of quantization costs ~44K–56K tokens of safe single-session context:** Moving from `oQ4e` (`22.4 GB` weights) to `oQ5e` (`26.5 GB`), `oQ6e` (`30.8 GB`), and `oQ8e` (`39.0 GB`) consumes `~4.1–8.2 GB` of the static `50.0 GiB` Metal ceiling per quantization tier, stepping the maximum healthy context down from **`300K` → `256K` → `200K` → `64K`**.
- **Prefix caching rescues warm TTFT even at `300K`:** With `99.86%–99.96%` warm prefix cache hit rates, Turn-2 TTFT drops from **`128.07 s` → `2.89 s`** (`44.3×` speedup) at `300K` on `oQ4e` and **`113.72 s` → `2.83 s`** (`40.2×`) at `256K` on `oQ5e`.
- **Note on the `oQ4e` decode dip vs. `256K`:** At `64K` warm decode (`64.18 tok/s`), `oQ4e` dipped at `128K`–`200K` (`27.02` → `23.33 tok/s`), recovered at `256K` (`31.27 tok/s`), and fell sharply at `300K` (`7.90 tok/s`, `free_gb_min=0.11 GB`), indicating that **`<= 256K`** is the high-throughput comfort zone even though `300K` executes safely without swap.

---

## 5. Track C: 20-Task Agentic Coding Quality & Failure Taxonomy

![Track C: Agentic Failure Taxonomy](results/charts/agentic_failure_taxonomy.png)

### 5.1 Aggregate Quality, Latency, and Efficiency

Across all 20 offline tasks (`80` trials total, `--reasoning-effort xhigh`, `0` infrastructure errors, `0` kernel panics, `0.0 MB` swap):

| Rank | Model | Quant (`BPW`) | Pass@1 (`Tasks`) | First-Try Clean | Blockers Passed | Reverse-Test Pass | Schema Viol. | Warm TTFT p50 | Median Decode (tok/s) | Median Solve Wall | Total Reasoning Tok | Total Wall | Solved / Hr | Peak Wired (All Tracks) | Health |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|
| **1** | **`oQ4e`** | `4.958` | **`50.0%` (`10/20`)** | `45.0%` (`9/20`) | `60.0%` (`12/20`) | `12.5%` (`1/8`) | `0.22%` | **`0.53 s`** | **`96.8`** | **`148 s`** (`212 s` all) | `274,054` | `4,834.6 s` | `7.45` | `45.15 GB` | **PASS** |
| **2** | **`oQ5e`** | `5.893` | **`50.0%` (`10/20`)** | **`50.0%` (`10/20`)** | **`65.0%` (`13/20`)** | **`14.3%` (`1/7`)** | **`0.00%`** | `0.61 s` | `90.5` | `174 s` (`260 s` all) | `249,355` | **`4,739.6 s`** | **`7.60`** | **`43.73 GB`** | **PASS** |
| **3** | **`oQ6e`** | `6.859` | `45.0%` (`9/20`) | `45.0%` (`9/20`) | `50.0%` (`10/20`) | `12.5%` (`1/8`) | `0.00%` | `0.67 s` | `85.7` | `200 s` (`274 s` all) | `252,662` | `5,452.6 s` | `5.94` | `44.77 GB` | **PASS** |
| **4** | **`oQ8e`** | `8.736` | `45.0%` (`9/20`) | `45.0%` (`9/20`) | `60.0%` (`12/20`) | `0.0%` (`0/7`) | `0.00%` | `0.73 s` | `77.0` | `168 s` (`273 s` all) | `260,647` | `5,268.2 s` | `6.15` | **`48.05 GB`** | **FAIL** |

*(Note: Reverse-test pass denominators reflect trials where the post-agent verifier reached reverse-test evaluation before a timeout/abort — `8` for `oQ4e`/`oQ6e`, `7` for `oQ5e`/`oQ8e`; `1/8` and `1/7` reflect `1` passing reverse test. Card median decode values reflect 20-trial `statistics.median`: `96.83`, `90.47`, `85.65`, `76.95` tok/s rounded to 1 decimal.)*

### 5.2 Per-Category Pass Rates & Failure Taxonomy

| Category (`n=4` each) | `oQ4e` | `oQ5e` | `oQ6e` | `oQ8e` | Primary Bottleneck Observed |
|---|---:|---:|---:|---:|---|
| **`tool_restraint`** | **`4/4` (`100%`)** | **`4/4` (`100%`)** | **`4/4` (`100%`)** | `3/4` (`75%`) | `oQ8e` failed `03_readonly_config_audit` (`16,481` reasoning tok overthink loop) |
| **`patch_scope`** | `3/4` (`75%`) | **`4/4` (`100%`)** | `3/4` (`75%`) | **`4/4` (`100%`)** | `oQ4e` & `oQ6e` hit `16,384`-tok turn limit + scope break on `02_cache_stampede_lease` |
| **`terminal_ops`** | **`2/4` (`50%`)** | `1/4` (`25%`) | `1/4` (`25%`) | **`2/4` (`50%`)** | Timeouts / max-turn exhaustion (`oQ5e`, `oQ6e`, `oQ8e/01`) and test regressions (`coherence` on `oQ4e/01`, `oQ5e/04`, `oQ8e/04`) |
| **`long_context_debug`** | **`1/4` (`25%`)** | **`1/4` (`25%`)** | `0/4` (`0%`) | `0/4` (`0%`) | `oQ4e`/`oQ5e` solved `03_event_sourcing_snapshot_skew`; `oQ6e`/`oQ8e` timed out or broke scope |
| **`bugfix_reverse`** | `0/4` (`0%`) | `0/4` (`0%`) | **`1/4` (`25%`)** | `0/4` (`0%`) | `oQ6e` solved `04_semver_prerelease_precedence`; `oQ4e`/`oQ5e`/`oQ8e` timed out in `xhigh` |

Across all 80 trials, **non-infrastructure failures split overwhelmingly into `execution` (`30–35%` = `6–7` trials/model)** and **`coherence` (`15–20%` = `3–4` trials/model)**, with **`verification` at `0–5%` (`0–1` trial/model)** and **`infrastructure` at `0%`**:

1. **Reasoning-token truncation & thinking-loop wall-clock tax:** At `reasoning_effort = xhigh`, models routinely hit the `16,384`-token `max_tokens_per_turn` ceiling in a single turn (for example, `oQ4e` on `bugfix_reverse/03`, `long_context_debug/01`, `patch_scope/02`, `terminal_ops/01`; `oQ5e` on `long_context_debug/01, 02, 04`, `terminal_ops/04`; `oQ6e` on `bugfix_reverse/03`, `long_context_debug/01`, `patch_scope/02`, `terminal_ops/03`; `oQ8e` on `long_context_debug/01, 04`, `terminal_ops/04`, `tool_restraint/03`). When decoded at `77.0 tok/s` (`oQ8e`) vs. `96.8 tok/s` (`oQ4e`), a single `16K`-token reasoning turn burns **`~213 s` vs. `~169 s`** of a `300 s` task deadline — explaining why `oQ8e` failed `long_context_debug` (`0/4`) and `bugfix_reverse` (`0/4`) by timing out (`execution`), despite `4/4` on `patch_scope`.
2. **Negligible quantization degradation on `oQe` MoE:** Between `4.958 bpw` (`oQ4e`) and `8.736 bpw` (`oQ8e`), Pass@1 did not rise (`50% → 50% → 45% → 45%`). With `n=20` single-trial binomial variance (`SE ≈ 11.2%`), the `50%` vs `45%` difference (`1` task) is within single-trial stochastic noise — establishing that **`oQ4e` loses zero measurable agentic coding capability relative to `oQ5e`–`oQ8e` on this suite**, while preserving decisive advantages in speed (`+25.7%` faster median decode vs `oQ8e`), concurrency (`8×` vs `1×`), and context headroom (`3.95×` actual tokens, `4.69×` nominal target depth vs `oQ8e`).

---

## 6. Pareto Frontier & Daily-Driver Recommendation

![Quality vs Memory Pareto Frontier](results/charts/pareto_quality_vs_memory.png)

Plotting **Track C Pass@1 (%)** against **all-track Peak Wired Memory (GB)** (`oQ4e` `45.15 GB`, `oQ5e` `43.73 GB`, `oQ6e` `44.77 GB`, `oQ8e` `48.05 GB`):

- **`qwen4-35b-a3b-oq4e` (`oQ4e-mtp`)** is the **#1 overall recommendation** for daily local coding agents on Apple Silicon 64 GB UMA (`Pass@1 = 50.0%`, `warm TTFT p50 = 0.53 s`, `decode = 96.8 tok/s`, **`300K`** healthy context, **`8`** purge-free subagents with `--hot-cache-max-size 8GB`, `22.40 GB` weights, `0 MB` swap, `0` panics).
- **`qwen4-35b-a3b-oq5e` (`oQ5e-mtp`)** is the **runner-up / lowest-peak-wired healthy profile** (`Pass@1 = 50.0%`, `100%` on `patch_scope` and `tool_restraint`, `0.00%` schema violations, peak wired across Tracks A–C capped cleanly at `43.73 GB`, **Quality/GB = `1.143`**, **`256K`** healthy context, **`8`** clean subagents @ `8GB`).
- **`oQ6e`** (`200K`, `6` subagents) and **`oQ8e`** (`64K`, `1` clean subagent, `48.05 GB` > `47.5 GB` threshold during Track A `N=4`) surrender context and concurrency headroom on 64 GB machines without improving Pass@1.

---

## 7. Threats to Validity & Future Work

1. **Single-trial sample size (`n=1` per quant × 20 tasks):** With `20` tasks per quant (`SE ≈ 11%` at `p = 0.5`), the `1`-task spread (`10/20` vs `9/20`) between `oQ4e/oQ5e` and `oQ6e/oQ8e` should be interpreted as parity in quality rather than proof that lower bitwidth beats 8-bit in pure reasoning accuracy; rather, `oQ4e` wins unambiguously on the **latency × memory × context × concurrency** Pareto frontier at equivalent measured quality. Multi-trial `pass^k` (`k=3`) and lower reasoning-effort comparisons (`high` vs `xhigh`) are natural next experiments.
2. **Task wall-clock (`300 s–420 s`) coupling to `xhigh` reasoning:** Using a `16,384`-token per-turn ceiling with `xhigh` effort amplified `execution` timeouts when models entered deep verification loops; evaluating `reasoning_effort = medium/high` on `M5-Bench` will quantify the thinking-budget Pareto curve directly.
3. **Hardware specificity:** Results generalize to 64 GB Apple Silicon hosts operating under macOS `50.0 GiB` default Metal wired caps (`iogpu.wired_limit_mb=51200`); `128 GB`+ M-series hosts remove the Track B/Track A `oQ6e`/`oQ8e` capacity wall while preserving the bandwidth-limited `tok/s` scaling ordering.

---

## 8. Reproducibility

All task definitions, Harbor sandboxes, FrontierCode verifiers, `oMLX` telemetry collectors, raw result JSONs (`results/<model_id>/{concurrency,context,agentic}.json`), model cards (`results/cards/`), charts (`results/charts/`), and `REPORT.html` are versioned at tag `v1.0.0`:

```bash
git clone https://github.com/yash0530/M5-Bench.git && cd M5-Bench
python3.12 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/pytest -v
.venv/bin/m5bench doctor --model models/qwen4-35b-a3b-oq4e.toml
.venv/bin/m5bench run --model models/qwen4-35b-a3b-oq4e.toml --ns 1,2,3,4,6,8 --hot-cache-sizes 2GB,8GB --depths 64k,128k,200k,256k,300k,350k,384k --hard-stop-wired-gb 47.5 --trials 1
.venv/bin/m5bench validate --results results --models qwen4-35b-a3b-oq4e,qwen4-35b-a3b-oq5e,qwen4-35b-a3b-oq6e,qwen4-35b-a3b-oq8e
.venv/bin/m5bench report --models-dir models --results-dir results
```
