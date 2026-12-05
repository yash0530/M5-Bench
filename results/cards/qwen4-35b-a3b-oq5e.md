# M5-Bench Model Card: `qwen4-35b-a3b-oq5e`

_Generated 2026-12-05 03:50 UTC by `m5bench report`._

> **Verdict:** Capable (50.0% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 256K context.

## Provenance

| Field | Value |
|---|---|
| Model ID | qwen4-35b-a3b-oq5e |
| Repository | mlx-community/Qwen4-35B-A3B-oQ5e-mtp |
| Architecture | Qwen4 MoE 35B-A3B + 20.5B N-gram PLE + 2B MTP |
| Quantization | oQ5e-mtp (5.893 bpw; backbone 5.706 bpw) |
| Engine | omlx |
| Resident weights | 26.50 GB |
| Runtime flags | MTP=on (depth 2), PLE-SSD=on, A8 prefill=on, TurboQuant KV=off |
| Sampling | T=1.0, top_p=0.95, top_k=20, min_p=0.0, effort=xhigh |
| Cache config | hot=2GB (write-through=True), SSD=40GB, guard=46 GB |
| Hardware | chip=Apple M5 Pro, memory_gb=64.0, os_version=27.2.1 |
| Tracks present | A, B, C |

## Concurrency & Cache-Purge Envelope (Track A)

**Max subagents without hot-cache purge:** 6 @ 2GB; 8 @ 8GB

| N | Hot cache | OK | Hot evictions | SSD loads | Turn-2 cached | Turn-2 TTFT p50 | Turn-2 TTFT p95 | Agg decode tok/s | MTP parked | Pressure | Peak wired GB | Swap MB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 2GB | 1/1 | 0 | 6 | 98.4% | 0.56 s | 0.56 s | 62.9 | no | normal | 32.3 | 0 |
| 2 | 2GB | 2/2 | 0 | 12 | 98.4% | 0.94 s | 0.96 s | 70.9 | no | normal | 35.0 | 0 |
| 3 | 2GB | 3/3 | 0 | 18 | 98.4% | 1.35 s | 1.39 s | 73.6 | no | normal | 36.1 | 0 |
| 4 | 2GB | 4/4 | 0 | 24 | 98.4% | 1.70 s | 1.82 s | 82.9 | no | normal | 37.8 | 0 |
| 6 | 2GB | 6/6 | 0 | 36 | 98.4% | 1.93 s | 3.11 s | 76.6 | no | normal | 39.3 | 0 |
| 8 | 2GB | 8/8 | 5 | 48 | 98.4% | 2.75 s | 4.22 s | 73.1 | no | normal | 40.4 | 0 |
| 1 | 8GB | 1/1 | 0 | 6 | 98.4% | 0.53 s | 0.53 s | 64.8 | no | normal | 32.1 | 0 |
| 2 | 8GB | 2/2 | 0 | 12 | 98.4% | 0.96 s | 0.97 s | 80.6 | no | normal | 36.5 | 0 |
| 3 | 8GB | 3/3 | 0 | 18 | 98.4% | 1.32 s | 1.36 s | 74.8 | no | normal | 37.0 | 0 |
| 4 | 8GB | 4/4 | 0 | 24 | 98.4% | 1.65 s | 1.75 s | 78.2 | no | normal | 37.6 | 0 |
| 6 | 8GB | 6/6 | 0 | 36 | 98.4% | 1.93 s | 3.08 s | 74.3 | no | normal | 41.2 | 0 |
| 8 | 8GB | 8/8 | 0 | 48 | 98.4% | 2.80 s | 4.30 s | 70.5 | no | normal | 40.6 | 0 |

## Context Health Envelope (Track B)

**Max healthy context:** 256K (256,000 tokens; healthy = ok, peak wired <= 47.5 GB, 0 swap, 0 panics)

| Depth | Prompt tokens | Healthy | Recall | Cold TTFT | Cold prefill tok/s | Warm TTFT | Warm decode tok/s | Decode retention vs 64K | Peak wired GB | Min free GB | Swap MB | Pressure |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 64K | 76062 | yes | 3/3 | 28.49 s | 2670 | 0.88 s | 58.9 | 100.0% | 34.7 | 0.1 | 0 | normal |
| 128K | 128573 | yes | 3/3 | 50.40 s | 2551 | 1.30 s | 52.4 | 88.9% | 37.2 | 0.1 | 0 | normal |
| 200K | 200705 | yes | 3/3 | 84.40 s | 2378 | 2.48 s | 45.3 | 76.9% | 41.6 | 0.1 | 0 | normal |
| 256K | 256367 | yes | 3/3 | 113.72 s | 2254 | 2.83 s | 32.5 | 55.1% | 43.7 | 0.6 | 0 | normal |
| 300K | 300426 | no | 3/3 | 140.34 s | 2141 | n/a | n/a | n/a | 47.9 | 0.1 | 0 | soft |

## Quality & FrontierCode Reliability (Track C)

| Metric | Value |
|---|---|
| Pass@1 | 50.0% |
| Tasks passed | 10/20 |
| Blocker pass rate | 65.0% |
| Reverse-test pass rate | 14.3% |
| First-try pass rate | 50.0% |
| Schema violation rate | 0.00% |
| Median tokens to solution | 14,392 |

## Per-Category Pass Rate

| Category | Trials | Passed | Pass rate |
|---|---|---|---|
| bugfix_reverse | 4 | 0 | 0.0% |
| long_context_debug | 4 | 1 | 25.0% |
| patch_scope | 4 | 4 | 100.0% |
| terminal_ops | 4 | 1 | 25.0% |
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
| Agentic TTFT p50 (median over trials) | 0.61 s |
| Agentic TTFT p95 (worst trial) | 4.73 s |
| Decode tok/s median | 90.5 |
| Decode tok/s p95-low (worst trial) | 69.2 |
| Median trial wall time | 260 s |
| Turn-2 TTFT p99 (worst N) | 4.32 s |
| Peak aggregate decode tok/s | 82.9 |
| Warm TTFT p50 (card) | 0.61 s |
| Cold TTFT @64K | 28.49 s |
| Cold prefill @64K | 2670 tok/s |
| KV prefix-cache hit | 90.7% |
| Decode retention @ max healthy ctx | 55.1% |

## Memory, Swap & Panic Health

| Invariant | Observed | Status |
|---|---|---|
| Peak wired memory | 43.73 GB | PASS |
| Metal wired cap headroom | 6.27 GB | PASS |
| Swap growth (sum over runs) | 0 MB | PASS |
| Kernel panics | 0 | PASS |

## Composite Efficiency

| Metric | Value |
|---|---|
| Quality per GB (Pass@1 pp / peak wired GB) | 1.143 |
| Solved tasks per hour | 7.60 |
| Median tokens to solution | 14,392 |

## Verdict

Capable (50.0% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 256K context.
