# M5-Bench Model Card: `qwen4-35b-a3b-oq6e`

_Generated 2026-12-05 03:50 UTC by `m5bench report`._

> **Verdict:** Limited (45.0% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 200K context.

## Provenance

| Field | Value |
|---|---|
| Model ID | qwen4-35b-a3b-oq6e |
| Repository | mlx-community/Qwen4-35B-A3B-oQ6e-mtp |
| Architecture | Qwen4 MoE 35B-A3B + 20.5B N-gram PLE + 2B MTP |
| Quantization | oQ6e-mtp (6.859 bpw; backbone 6.665 bpw) |
| Engine | omlx |
| Resident weights | 30.80 GB |
| Runtime flags | MTP=on (depth 2), PLE-SSD=on, A8 prefill=on, TurboQuant KV=off |
| Sampling | T=1.0, top_p=0.95, top_k=20, min_p=0.0, effort=xhigh |
| Cache config | hot=2GB (write-through=True), SSD=40GB, guard=46 GB |
| Hardware | chip=Apple M5 Pro, memory_gb=64.0, os_version=27.2.1 |
| Tracks present | A, B, C |

## Concurrency & Cache-Purge Envelope (Track A)

**Max subagents without hot-cache purge:** 6 @ 2GB; 6 @ 8GB

| N | Hot cache | OK | Hot evictions | SSD loads | Turn-2 cached | Turn-2 TTFT p50 | Turn-2 TTFT p95 | Agg decode tok/s | MTP parked | Pressure | Peak wired GB | Swap MB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 2GB | 1/1 | 0 | 6 | 98.4% | 0.59 s | 0.59 s | 65.4 | no | normal | 36.1 | 0 |
| 2 | 2GB | 2/2 | 0 | 12 | 98.4% | 0.96 s | 0.98 s | 65.5 | no | normal | 40.6 | 0 |
| 3 | 2GB | 3/3 | 0 | 18 | 98.4% | 1.41 s | 1.45 s | 68.7 | no | normal | 40.0 | 0 |
| 4 | 2GB | 4/4 | 0 | 24 | 98.4% | 1.63 s | 2.22 s | 71.9 | no | normal | 40.7 | 0 |
| 6 | 2GB | 6/6 | 0 | 36 | 98.4% | 2.31 s | 3.17 s | 72.9 | no | normal | 42.9 | 0 |
| 8 | 2GB | 8/8 | 6 | 48 | 98.4% | 3.33 s | 4.47 s | 70.2 | no | soft | 43.2 | 0 |
| 1 | 8GB | 1/1 | 0 | 6 | 98.4% | 0.58 s | 0.58 s | 64.2 | no | normal | 36.3 | 0 |
| 2 | 8GB | 2/2 | 0 | 12 | 98.4% | 1.00 s | 1.02 s | 67.8 | no | normal | 40.6 | 0 |
| 3 | 8GB | 3/3 | 0 | 18 | 98.4% | 1.45 s | 1.48 s | 70.8 | no | normal | 39.8 | 0 |
| 4 | 8GB | 4/4 | 0 | 24 | 98.4% | 1.64 s | 2.23 s | 73.9 | no | normal | 41.2 | 0 |
| 6 | 8GB | 6/6 | 0 | 36 | 98.4% | 2.64 s | 2.97 s | 70.7 | no | normal | 42.2 | 0 |
| 8 | 8GB | 8/8 | 0 | 48 | 98.4% | 3.63 s | 4.49 s | 70.6 | no | soft | 43.1 | 0 |

## Context Health Envelope (Track B)

**Max healthy context:** 200K (200,000 tokens; healthy = ok, peak wired <= 47.5 GB, 0 swap, 0 panics)

| Depth | Prompt tokens | Healthy | Recall | Cold TTFT | Cold prefill tok/s | Warm TTFT | Warm decode tok/s | Decode retention vs 64K | Peak wired GB | Min free GB | Swap MB | Pressure |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 64K | 76062 | yes | 3/3 | 29.10 s | 2614 | 0.89 s | 64.9 | 100.0% | 38.7 | 0.2 | 0 | normal |
| 128K | 128573 | yes | 3/3 | 51.52 s | 2496 | 1.36 s | 48.3 | 74.3% | 41.4 | 0.2 | 0 | normal |
| 200K | 200705 | yes | 3/3 | 87.28 s | 2300 | 2.46 s | 38.6 | 59.5% | 44.8 | 0.1 | 0 | normal |
| 256K | 256367 | no | 3/3 | 123.17 s | 2081 | 3.12 s | 26.1 | 40.2% | 48.1 | 0.1 | 0 | soft |

## Quality & FrontierCode Reliability (Track C)

| Metric | Value |
|---|---|
| Pass@1 | 45.0% |
| Tasks passed | 9/20 |
| Blocker pass rate | 50.0% |
| Reverse-test pass rate | 12.5% |
| First-try pass rate | 45.0% |
| Schema violation rate | 0.00% |
| Median tokens to solution | 15,663 |

## Per-Category Pass Rate

| Category | Trials | Passed | Pass rate |
|---|---|---|---|
| bugfix_reverse | 4 | 1 | 25.0% |
| long_context_debug | 4 | 0 | 0.0% |
| patch_scope | 4 | 3 | 75.0% |
| terminal_ops | 4 | 1 | 25.0% |
| tool_restraint | 4 | 4 | 100.0% |

## Failure Taxonomy

| Class | Trials | Share |
|---|---|---|
| passed | 9 | 45.0% |
| execution | 7 | 35.0% |
| coherence | 3 | 15.0% |
| verification | 1 | 5.0% |
| infrastructure | 0 | 0.0% |

## Latency & Throughput Tails

| Metric | Value |
|---|---|
| Agentic TTFT p50 (median over trials) | 0.67 s |
| Agentic TTFT p95 (worst trial) | 4.18 s |
| Decode tok/s median | 85.7 |
| Decode tok/s p95-low (worst trial) | 70.0 |
| Median trial wall time | 274 s |
| Turn-2 TTFT p99 (worst N) | 4.52 s |
| Peak aggregate decode tok/s | 73.9 |
| Warm TTFT p50 (card) | 0.67 s |
| Cold TTFT @64K | 29.10 s |
| Cold prefill @64K | 2614 tok/s |
| KV prefix-cache hit | 91.9% |
| Decode retention @ max healthy ctx | 59.5% |

## Memory, Swap & Panic Health

| Invariant | Observed | Status |
|---|---|---|
| Peak wired memory | 44.77 GB | PASS |
| Metal wired cap headroom | 5.23 GB | PASS |
| Swap growth (sum over runs) | 0 MB | PASS |
| Kernel panics | 0 | PASS |

## Composite Efficiency

| Metric | Value |
|---|---|
| Quality per GB (Pass@1 pp / peak wired GB) | 1.005 |
| Solved tasks per hour | 5.94 |
| Median tokens to solution | 15,663 |

## Verdict

Limited (45.0% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 200K context.
