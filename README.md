# M5-Bench

**An Apple-Silicon benchmark for local coding agents. It measures quantization fidelity, verified multi-turn agentic coding reliability, and how many subagents and how much context your Mac can sustain before it degrades.**

M5-Bench combines a Terminal-Bench 2.0–style task suite (with FrontierCode 2.0 blocking scope and reverse-test verification) with low-level `oMLX` telemetry: KV-cache purges, NVMe SSD spillover, wired GPU memory, logit KL divergence, swap, and kernel panics. Each model gets one publishable **Model Card**, and the reporter answers one question: *which configuration should I run on this machine?*

> Status: **`v2.0.0` complete** — 4-quant `Qwen4-35B-A3B` sweep (`oQ4e`/`oQ5e`/`oQ6e`/`oQ8e`) across **5 Tracks (`A, B @ 52 GiB, Q, C, D`)**, **`40` tasks × `2` trials (`320` agentic trials)**, **`PARITY: OK (0 errors, 36 warnings)`**, **`0` kernel panics**. Read **[`PAPER.md`](PAPER.md)** ([LaTeX](docs/paper.tex)), **[`results/LEADERBOARD.md`](results/LEADERBOARD.md)**, **[`results/REPORT.html`](results/REPORT.html)**, and **[`docs/PROGRESS.md`](docs/PROGRESS.md)**.

---

## Why M5-Bench?

Existing coding-agent leaderboards measure quality on datacenter GPUs. On a 64 GB unified-memory Mac, quality is coupled directly to memory geometry:

- **Quantization trades bitwidth against KV headroom and speed.** `oQ4e`–`oQ8e` differ in next-token logit KL *and* in resident weight size (`22.4`–`39.0 GB`) and decode throughput (`91.6` → `76.2 tok/s`).
- **Concurrency & SSD spillover are bounded by live GPU KV.** Parallel subagents hold non-deduplicated in-flight KV tensors (`Track A`), while `8` independent turn-taking sessions overflow an `8 GB` hot RAM cache and rely on NVMe SSD KV spillover (`Track D`).
- **Context depth is bounded by the Metal wired cap.** Close to macOS's `iogpu.wired_limit_mb` ceiling (`53,248 MiB = 52.0 GiB`, `49.0 GB` healthy threshold), models hit `soft`/`hard` pressure, swap, or kernel panics.

M5-Bench measures all five dimensions serially on bare-metal macOS and enforces **zero kernel panic / pressure-aware swap** invariants.

## Architecture

| Track | What it measures | Key outputs |
|---|---|---|
| **A: Concurrency & Cache-Purge** | Sweeps `N ∈ {1,2,3,4,6,8}` concurrent subagents × `2GB`/`8GB` hot cache on a `19,473`-token shared prefix. | `max_subagents_no_purge` (`2GB` / `8GB`) |
| **B: Context Health (`52 GiB`)** | Sweeps `64K` → `358K+` with 3-needle recall, cold prefill, warm decode retention, and `49.0 GB` wired guard. | `max_healthy_ctx_tokens` |
| **Q: Quantization Fidelity** | `40` greedy (`T=0.0`, `seed=42`) exact-match prompts (`code`, `math`, `multihop`, `schema`) + `20` logit probes (`top_logprobs=20`). | `exact_match_rate`, `kl_vs_ref`, `top1_agreement` |
| **C: Agentic Quality (`40×2`)** | `40` Harbor-format tasks across `10` categories (`2` trials each, `900s`, `40` turns, `24,576` tok/turn, length-truncation recovery). | `Pass@1` (+ bootstrap CI), `Pass^2`, `Pass@2`, taxonomy |
| **D: Joint `N × Ctx` & SSD Spill** | Burst shared-prefix (`N ∈ {2,4,8} × 32K..256K`) + Staggered `N=8` independent sessions (`M ∈ {1,2}`) under `8GB` hot + `80GB` SSD cache. | Operating zones (`hot_ram`..`unsafe`), R2 SSD TTFT |

Full definitions are in [`docs/METHODOLOGY.md`](docs/METHODOLOGY.md).

## Headline `v2.0.0` Results (Apple M5 Pro, 64 GB UMA, `52.0 GiB` Metal Cap)

| # | Model | Pass@1 (`80` trials) | Tasks (Any-2) | `Pass^2` | Greedy Q | KL vs `oQ8e` | Warm TTFT p50 | Decode tok/s | Peak Wired | Max Subagents (`2G`/`8G`) | Healthy Ctx (`52 GiB`) | Health |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | **`qwen4-35b-a3b-oq4e`** | **76.2%** (`61/80`) | `36/40` | `62.5%` | `95.0%` (`38/40`) | `0.3212` | `0.48 s` | `91.6` | `44.7 GB` | `6` / `8` | **`300K`** | `OK` |
| 2 | **`qwen4-35b-a3b-oq6e`** | **76.2%** (`61/80`) | `34/40` | **67.5%** | `95.0%` (`38/40`) | **0.0460** | `0.55 s` | `84.3` | `48.1 GB` | `6` / `6` | `256K` | `OK` |
| 3 | **`qwen4-35b-a3b-oq5e`** | `75.0%` (`60/80`) | `36/40` | `60.0%` | **97.5%** (`39/40`) | `0.0927` | `0.52 s` | `87.9` | **44.2 GB** | `6` / `8` | `256K` | `OK` |
| 4 | **`qwen4-35b-a3b-oq8e`** | `66.2%` (`53/80`) | `31/40` | `55.0%` | **97.5%** (`39/40`) | `0.0000` | `0.60 s` | `76.2` | `48.0 GB` | `1` / `1` | `64K` | `OK` |

- **Recommended Daily Driver:** `qwen4-35b-a3b-oq4e` (`oQ4e-mtp`, `4.958 bpw`, `22.40 GB` weights, `Quality/GB = 1.705`) with `hot_cache_max_size = "8GB"`, `paged_ssd_cache_max_size = "80GB"`, `memory_guard_gb = 46`, context `<= 300K` (`<= 256K` for optimal decode speed).
- **Leanest / Fastest-Solve Alternative:** `qwen4-35b-a3b-oq5e` (`44.19 GB` peak wired, `154.5 s` median solve wall, `10.87` solved tasks/hr, `0.0927` KL).

## Quick start

```bash
git clone https://github.com/yash0530/M5-Bench.git
cd M5-Bench
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 1. Pre-flight: hardware snapshot, single-server check, memory/swap baseline
m5bench doctor --model models/qwen4-35b-a3b-oq4e.toml

# 2. Run Tracks A, B, C, Q, D for a model (with checkpoint/resume)
m5bench run --model models/qwen4-35b-a3b-oq4e.toml --reasoning-effort high --timeout-override 900 --max-turns-override 40 --trials 2 --resume

# 3. Validate parity and build Model Cards, LEADERBOARD.md, 6 charts, and REPORT.html
m5bench validate --results results --models qwen4-35b-a3b-oq4e,qwen4-35b-a3b-oq5e,qwen4-35b-a3b-oq6e,qwen4-35b-a3b-oq8e
m5bench report --models-dir models --results-dir results
```

## Task suite (`40` tasks across `10` categories)

Every task satisfies the **Oracle = 1 / Nop = 0** invariant (`40/40` verified):

| Category | Tasks | Exercises |
|---|---:|---|
| `algo_precision` | 4 | Exact sweep-line intervals, Bellman-Ford negative cycles, Decimal orderbook, Thompson NFA regex |
| `bugfix_reverse` | 4 | Reproduce & fix bugs + reverse-classical regression tests failing on base |
| `concurrency_races` | 4 | Lock-ordering deadlock, async singleflight cancellation, token-bucket clock skew, actor backpressure |
| `long_context_debug` | 4 | Cross-file debugging across 18K–28K token multi-module repositories |
| `multi_hop_synthesis` | 4 | Cross-spec IAM policy chains, FX routing graphs, feature-flag precedence, distributed fencing |
| `patch_scope` | 4 | Tight surgical fixes/features under strict git-diff scope blockers and protected files |
| `security_hardening` | 4 | JWT alg confusion, archive zip-slip, SSRF URL canonicalizer, parameterized SQLite builder |
| `spec_synthesis` | 4 | Greenfield RFC/protocol synthesis: cron+`zoneinfo` DST, LSM-tree WAL/compactor, RFC 9111 HTTP cache, LWW+RGA CRDT |
| `terminal_ops` | 4 | Broken build matrices, `git bisect` archaeology, log stream pipelines, SQLite WAL recovery |
| `tool_restraint` | 4 | Multi-tool precision, exact JSON/CLI contracts, and strict negative-constraint adherence |

## Results & Artifacts

| Artifact | Description |
|---|---|
| [`results/LEADERBOARD.md`](results/LEADERBOARD.md) | Cross-model ranking and **Recommended Config on M5 Pro 64 GB** |
| `results/cards/<model_id>.md` | Per-model Model Card across Tracks A, B, Q, C, and D |
| `results/charts/*.png / *.svg` | 6 charts: Pareto, Concurrency/Cache-Purge, Context Envelope, Failure Taxonomy, Track Q Fidelity & `Pass^k`, Track D Joint Envelope |
| `results/REPORT.html` | Self-contained HTML report with all 6 embedded charts |
| [`PAPER.md`](PAPER.md) / [`docs/paper.tex`](docs/paper.tex) | Full `v2.0.0` empirical study |

## Running the tests

```bash
.venv/bin/pytest -v
.venv/bin/m5bench verify-tasks -v
```

## License

MIT. See [`LICENSE`](LICENSE).
