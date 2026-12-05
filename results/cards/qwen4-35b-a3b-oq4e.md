# M5-Bench Model Card: `qwen4-35b-a3b-oq4e`

_Generated 2026-12-05 03:50 UTC by `m5bench report`._

> **Verdict:** Capable (50.0% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 300K context.

## Provenance

| Field | Value |
|---|---|
| Model ID | qwen4-35b-a3b-oq4e |
| Repository | mlx-community/Qwen4-35B-A3B-oQ4e-mtp |
| Architecture | Qwen4 MoE 35B-A3B + 20.5B N-gram PLE + 2B MTP |
| Quantization | oQ4e-mtp (4.958 bpw; backbone 4.797 bpw) |
| Engine | omlx |
| Resident weights | 22.40 GB |
| Runtime flags | MTP=on (depth 2), PLE-SSD=on, A8 prefill=on, TurboQuant KV=off |
| Sampling | T=1.0, top_p=0.95, top_k=20, min_p=0.0, effort=xhigh |
| Cache config | hot=2GB (write-through=True), SSD=40GB, guard=46 GB |
| Hardware | chip=Apple M5 Pro, memory_gb=64.0, os_version=27.2.1 |
| Tracks present | A, B, C |

## Concurrency & Cache-Purge Envelope (Track A)

**Max subagents without hot-cache purge:** 6 @ 2GB; 8 @ 8GB

| N | Hot cache | OK | Hot evictions | SSD loads | Turn-2 cached | Turn-2 TTFT p50 | Turn-2 TTFT p95 | Agg decode tok/s | MTP parked | Pressure | Peak wired GB | Swap MB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 2GB | 1/1 | 0 | 6 | 98.4% | 0.51 s | 0.51 s | 70.6 | no | normal | 28.3 | 0 |
| 2 | 2GB | 2/2 | 0 | 12 | 98.4% | 0.94 s | 0.98 s | 68.3 | no | normal | 33.5 | 0 |
| 3 | 2GB | 3/3 | 0 | 18 | 98.4% | 1.27 s | 1.31 s | 85.3 | no | normal | 32.5 | 0 |
| 4 | 2GB | 4/4 | 0 | 24 | 98.4% | 1.60 s | 1.71 s | 78.8 | no | normal | 33.8 | 0 |
| 6 | 2GB | 6/6 | 0 | 36 | 98.4% | 1.99 s | 3.03 s | 81.1 | no | normal | 36.4 | 0 |
| 8 | 2GB | 8/8 | 8 | 48 | 98.4% | 2.79 s | 4.02 s | 77.5 | no | normal | 37.5 | 0 |
| 1 | 8GB | 1/1 | 0 | 6 | 98.4% | 0.50 s | 0.50 s | 73.1 | no | normal | 28.3 | 0 |
| 2 | 8GB | 2/2 | 0 | 12 | 98.4% | 0.86 s | 0.88 s | 80.2 | no | normal | 33.4 | 0 |
| 3 | 8GB | 3/3 | 0 | 18 | 98.4% | 1.22 s | 1.26 s | 77.4 | no | normal | 32.2 | 0 |
| 4 | 8GB | 4/4 | 0 | 24 | 98.4% | 1.60 s | 1.71 s | 83.9 | no | normal | 33.6 | 0 |
| 6 | 8GB | 6/6 | 0 | 36 | 98.4% | 1.92 s | 2.94 s | 77.7 | no | normal | 35.2 | 0 |
| 8 | 8GB | 8/8 | 0 | 48 | 98.4% | 2.74 s | 3.97 s | 78.8 | no | normal | 37.5 | 0 |

## Context Health Envelope (Track B)

**Max healthy context:** 300K (300,000 tokens; healthy = ok, peak wired <= 47.5 GB, 0 swap, 0 panics)

| Depth | Prompt tokens | Healthy | Recall | Cold TTFT | Cold prefill tok/s | Warm TTFT | Warm decode tok/s | Decode retention vs 64K | Peak wired GB | Min free GB | Swap MB | Pressure |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 64K | 76062 | yes | 3/3 | 26.05 s | 2920 | 0.83 s | 64.2 | 100.0% | 30.7 | 0.3 | 0 | normal |
| 128K | 128573 | yes | 3/3 | 46.49 s | 2766 | 1.30 s | 27.0 | 42.1% | 33.4 | 0.4 | 0 | normal |
| 200K | 200705 | yes | 3/3 | 77.98 s | 2574 | 1.85 s | 23.3 | 36.3% | 37.6 | 0.2 | 0 | normal |
| 256K | 256367 | yes | 3/3 | 104.90 s | 2444 | 2.79 s | 31.3 | 48.7% | 41.0 | 0.1 | 0 | normal |
| 300K | 300426 | yes | 3/3 | 128.07 s | 2346 | 2.89 s | 7.9 | 12.3% | 45.1 | 0.1 | 0 | normal |
| 350K | 0 | no | 0/3 | 0.00 s | 0 | n/a | n/a | n/a | 0.0 | 0.0 | 0 | normal |

## Quality & FrontierCode Reliability (Track C)

| Metric | Value |
|---|---|
| Pass@1 | 50.0% |
| Tasks passed | 10/20 |
| Blocker pass rate | 60.0% |
| Reverse-test pass rate | 12.5% |
| First-try pass rate | 45.0% |
| Schema violation rate | 0.22% |
| Median tokens to solution | 13,598 |

## Per-Category Pass Rate

| Category | Trials | Passed | Pass rate |
|---|---|---|---|
| bugfix_reverse | 4 | 0 | 0.0% |
| long_context_debug | 4 | 1 | 25.0% |
| patch_scope | 4 | 3 | 75.0% |
| terminal_ops | 4 | 2 | 50.0% |
| tool_restraint | 4 | 4 | 100.0% |

## Failure Taxonomy

| Class | Trials | Share |
|---|---|---|
| passed | 10 | 50.0% |
| execution | 6 | 30.0% |
| coherence | 4 | 20.0% |
| verification | 0 | 0.0% |
| infrastructure | 0 | 0.0% |

## Latency & Throughput Tails

| Metric | Value |
|---|---|
| Agentic TTFT p50 (median over trials) | 0.53 s |
| Agentic TTFT p95 (worst trial) | 3.32 s |
| Decode tok/s median | 96.8 |
| Decode tok/s p95-low (worst trial) | 76.8 |
| Median trial wall time | 212 s |
| Turn-2 TTFT p99 (worst N) | 4.05 s |
| Peak aggregate decode tok/s | 85.3 |
| Warm TTFT p50 (card) | 0.53 s |
| Cold TTFT @64K | 26.05 s |
| Cold prefill @64K | 2920 tok/s |
| KV prefix-cache hit | 91.5% |
| Decode retention @ max healthy ctx | 12.3% |

## Memory, Swap & Panic Health

| Invariant | Observed | Status |
|---|---|---|
| Peak wired memory | 45.15 GB | PASS |
| Metal wired cap headroom | 4.85 GB | PASS |
| Swap growth (sum over runs) | 0 MB | PASS |
| Kernel panics | 0 | PASS |

## Composite Efficiency

| Metric | Value |
|---|---|
| Quality per GB (Pass@1 pp / peak wired GB) | 1.107 |
| Solved tasks per hour | 7.45 |
| Median tokens to solution | 13,598 |

## Verdict

Capable (50.0% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 300K context.
