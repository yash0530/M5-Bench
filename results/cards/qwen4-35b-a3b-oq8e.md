# M5-Bench Model Card: `qwen4-35b-a3b-oq8e`

_Generated 2026-12-05 03:50 UTC by `m5bench report`._

> **Verdict:** Limited (45.0% Pass@1) | peak wired 48.0 GB exceeds 47.5 GB healthy threshold | 1 purge-free subagents, healthy to 64K context.

## Provenance

| Field | Value |
|---|---|
| Model ID | qwen4-35b-a3b-oq8e |
| Repository | mlx-community/Qwen4-35B-A3B-oQ8e-mtp |
| Architecture | Qwen4 MoE 35B-A3B + 20.5B N-gram PLE + 2B MTP |
| Quantization | oQ8e-mtp (8.736 bpw; backbone 8.495 bpw) |
| Engine | omlx |
| Resident weights | 39.00 GB |
| Runtime flags | MTP=on (depth 2), PLE-SSD=on, A8 prefill=on, TurboQuant KV=off |
| Sampling | T=1.0, top_p=0.95, top_k=20, min_p=0.0, effort=xhigh |
| Cache config | hot=2GB (write-through=True), SSD=40GB, guard=46 GB |
| Hardware | chip=Apple M5 Pro, memory_gb=64.0, os_version=27.2.1 |
| Tracks present | A, B, C |

## Concurrency & Cache-Purge Envelope (Track A)

**Max subagents without hot-cache purge:** 1 @ 2GB; 1 @ 8GB

| N | Hot cache | OK | Hot evictions | SSD loads | Turn-2 cached | Turn-2 TTFT p50 | Turn-2 TTFT p95 | Agg decode tok/s | MTP parked | Pressure | Peak wired GB | Swap MB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 2GB | 1/1 | 0 | 6 | 98.4% | 0.59 s | 0.59 s | 61.1 | no | normal | 43.7 | 0 |
| 2 | 2GB | 2/2 | 0 | 12 | 98.4% | 1.04 s | 1.51 s | 63.4 | no | soft | 44.7 | 0 |
| 3 | 2GB | 3/3 | 0 | 18 | 98.4% | 1.40 s | 1.45 s | 65.8 | no | soft | 46.4 | 0 |
| 4 | 2GB | 4/4 | 0 | 24 | 98.4% | 2.25 s | 2.76 s | 63.7 | no | hard | 48.0 | 0 |
| 1 | 8GB | 1/1 | 0 | 6 | 98.4% | 0.57 s | 0.57 s | 65.6 | no | normal | 43.7 | 0 |
| 2 | 8GB | 2/2 | 0 | 12 | 98.4% | 1.00 s | 1.02 s | 66.6 | no | soft | 44.8 | 0 |
| 3 | 8GB | 3/3 | 0 | 18 | 98.4% | 1.44 s | 1.48 s | 64.8 | no | soft | 45.9 | 0 |
| 4 | 8GB | 4/4 | 0 | 24 | 98.4% | 2.23 s | 2.75 s | 65.0 | no | hard | 47.9 | 0 |

## Context Health Envelope (Track B)

**Max healthy context:** 64K (64,000 tokens; healthy = ok, peak wired <= 47.5 GB, 0 swap, 0 panics)

| Depth | Prompt tokens | Healthy | Recall | Cold TTFT | Cold prefill tok/s | Warm TTFT | Warm decode tok/s | Decode retention vs 64K | Peak wired GB | Min free GB | Swap MB | Pressure |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 64K | 76062 | yes | 3/3 | 29.77 s | 2555 | 1.05 s | 63.1 | 100.0% | 45.3 | 0.1 | 0 | soft |
| 128K | 0 | no | 0/3 | 0.00 s | 0 | n/a | n/a | n/a | 0.0 | 0.0 | 0 | normal |

## Quality & FrontierCode Reliability (Track C)

| Metric | Value |
|---|---|
| Pass@1 | 45.0% |
| Tasks passed | 9/20 |
| Blocker pass rate | 60.0% |
| Reverse-test pass rate | 0.0% |
| First-try pass rate | 45.0% |
| Schema violation rate | 0.00% |
| Median tokens to solution | 12,100 |

## Per-Category Pass Rate

| Category | Trials | Passed | Pass rate |
|---|---|---|---|
| bugfix_reverse | 4 | 0 | 0.0% |
| long_context_debug | 4 | 0 | 0.0% |
| patch_scope | 4 | 4 | 100.0% |
| terminal_ops | 4 | 2 | 50.0% |
| tool_restraint | 4 | 3 | 75.0% |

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
| Agentic TTFT p50 (median over trials) | 0.73 s |
| Agentic TTFT p95 (worst trial) | 3.43 s |
| Decode tok/s median | 77.0 |
| Decode tok/s p95-low (worst trial) | 59.5 |
| Median trial wall time | 273 s |
| Turn-2 TTFT p99 (worst N) | 2.81 s |
| Peak aggregate decode tok/s | 66.6 |
| Warm TTFT p50 (card) | 0.73 s |
| Cold TTFT @64K | 29.77 s |
| Cold prefill @64K | 2555 tok/s |
| KV prefix-cache hit | 91.5% |
| Decode retention @ max healthy ctx | 100.0% |

## Memory, Swap & Panic Health

| Invariant | Observed | Status |
|---|---|---|
| Peak wired memory | 48.05 GB | FAIL |
| Metal wired cap headroom | 1.95 GB | PASS |
| Swap growth (sum over runs) | 0 MB | PASS |
| Kernel panics | 0 | PASS |

## Composite Efficiency

| Metric | Value |
|---|---|
| Quality per GB (Pass@1 pp / peak wired GB) | 0.936 |
| Solved tasks per hour | 6.15 |
| Median tokens to solution | 12,100 |

## Verdict

Limited (45.0% Pass@1) | peak wired 48.0 GB exceeds 47.5 GB healthy threshold | 1 purge-free subagents, healthy to 64K context.
