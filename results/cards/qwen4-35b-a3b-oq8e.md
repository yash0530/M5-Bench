# M5-Bench Model Card: `qwen4-35b-a3b-oq8e`

_Generated 2026-12-06 10:53 UTC by `m5bench report`._

> **Verdict:** Capable (66.2% Pass@1) | HEALTHY | 1 purge-free subagents, healthy to 64K context.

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
| Tracks present | A, B, C, Q, D |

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

**Max healthy context:** 64K (64,000 tokens; healthy = ok, peak wired <= 49.0 GB, 0 swap, 0 panics)

| Depth | Prompt tokens | Healthy | Recall | Cold TTFT | Cold prefill tok/s | Warm TTFT | Warm decode tok/s | Decode retention vs 64K | Peak wired GB | Min free GB | Swap MB | Pressure |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 64K | 76062 | yes | 3/3 | 31.09 s | 2447 | 1.11 s | 49.7 | 100.0% | 46.2 | 0.2 | 0 | soft |
| 128K | 0 | no | 0/3 | 0.00 s | 0 | n/a | n/a | n/a | 0.0 | 0.0 | 0 | normal |

## Quality & FrontierCode Reliability (Track C)

| Metric | Value |
|---|---|
| Pass@1 (95% bootstrap CI) | 66.2% [53.8%, 78.8%] |
| Pass^2 (all 2 trials) | 55.0% |
| Pass@2 (any of 2) | 77.5% |
| Trials per task | 2 |
| Tasks passed | 31/40 |
| Blocker pass rate | 68.8% |
| Reverse-test pass rate | 69.6% |
| First-try pass rate | 58.8% |
| Schema violation rate | 1.45% |
| Median tokens to solution | 11,700 |

## Quantization Fidelity & Logit Calibration (Track Q)

| Metric | Value |
|---|---|
| Greedy exact-match (T=0.0) | 39/40 (97.5%) |
| Domain exact-match | code: 100%, math: 90%, multihop: 100%, schema: 100% |
| KL divergence vs ref | 0.00000 |
| Top-1 logit agreement | 100.0% |
| Mean NLL vs ref top-1 | 0.0751 |
| Logprobs probes | 20 (logprobs=yes) |

## Joint Subagent × Context Envelope (Track D)

| Mode | Prefix | Sessions | In-flight | Context | OK | Zone | Hot evictions | SSD loads | R1 TTFT p50 | R2 TTFT p50 | R2 TTFT p95 | R2 cached | Peak wired GB | Swap MB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| burst | shared | 2 | 2 | 32K | 4/4 | throttled | 0 | 10 | 19.64 s | 1.01 s | 1.09 s | 99.8% | 44.6 | 0 |
| burst | shared | 2 | 2 | 64K | 4/4 | throttled | 0 | 16 | 39.13 s | 1.37 s | 1.46 s | 99.9% | 45.7 | 0 |
| burst | shared | 2 | 2 | 128K | 0/4 | unsafe | 0 | 0 | 0.00 s | 0.00 s | 0.00 s | 0.0% | 51.6 | 0 |
| burst | shared | 4 | 4 | 32K | 8/8 | throttled | 0 | 18 | 108.84 s | 4.57 s | 5.04 s | 93.4% | 45.9 | 0 |
| burst | shared | 4 | 4 | 64K | 1/8 | rejected | 0 | 0 | 25.39 s | 0.00 s | 0.00 s | 0.0% | 47.3 | 0 |
| burst | shared | 8 | 8 | 32K | 1/16 | rejected | 0 | 0 | 12.14 s | 0.00 s | 0.00 s | 0.0% | 48.4 | 0 |
| staggered | independent | 8 | 1 | 32K | 11/16 | rejected | 17 | 36 | 28.72 s | 1.56 s | 1.61 s | 99.9% | 46.4 | 0 |
| staggered | independent | 8 | 2 | 32K | 1/16 | unsafe | 0 | 0 | 29.18 s | 0.00 s | 0.00 s | 0.0% | 52.8 | 0 |

## Per-Category Pass Rate

| Category | Trials | Passed | Pass rate |
|---|---|---|---|
| algo_precision | 8 | 0 | 0.0% |
| bugfix_reverse | 8 | 6 | 75.0% |
| concurrency_races | 8 | 6 | 75.0% |
| long_context_debug | 8 | 5 | 62.5% |
| multi_hop_synthesis | 8 | 6 | 75.0% |
| patch_scope | 8 | 8 | 100.0% |
| security_hardening | 8 | 4 | 50.0% |
| spec_synthesis | 8 | 2 | 25.0% |
| terminal_ops | 8 | 8 | 100.0% |
| tool_restraint | 8 | 8 | 100.0% |

## Failure Taxonomy

| Class | Trials | Share |
|---|---|---|
| passed | 53 | 66.2% |
| execution | 8 | 10.0% |
| coherence | 0 | 0.0% |
| verification | 19 | 23.8% |
| infrastructure | 0 | 0.0% |

## Latency & Throughput Tails

| Metric | Value |
|---|---|
| Agentic TTFT p50 (median over trials) | 0.60 s |
| Agentic TTFT p95 (worst trial) | 4.74 s |
| Decode tok/s median | 76.1 |
| Decode tok/s p95-low (worst trial) | 56.1 |
| Median trial wall time | 243 s |
| Turn-2 TTFT p99 (worst N) | 2.81 s |
| Peak aggregate decode tok/s | 66.6 |
| Warm TTFT p50 (card) | 0.60 s |
| Cold TTFT @64K | 31.09 s |
| Cold prefill @64K | 2447 tok/s |
| KV prefix-cache hit | 95.0% |
| Decode retention @ max healthy ctx | 100.0% |

## Memory, Swap & Panic Health

| Invariant | Observed | Status |
|---|---|---|
| Peak wired memory | 48.05 GB | PASS |
| Metal wired cap headroom | 3.95 GB | PASS |
| Swap growth (sum over runs) | 0 MB | PASS |
| Kernel panics | 0 | PASS |

## Composite Efficiency

| Metric | Value |
|---|---|
| Quality per GB (Pass@1 pp / peak wired GB) | 1.379 |
| Solved tasks per hour | 8.42 |
| Median tokens to solution | 11,700 |

## Verdict

Capable (66.2% Pass@1) | HEALTHY | 1 purge-free subagents, healthy to 64K context.
