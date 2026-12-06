# M5-Bench Model Card: `qwen4-35b-a3b-oq6e`

_Generated 2026-12-06 10:53 UTC by `m5bench report`._

> **Verdict:** Strong (76.2% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 256K context.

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
| Tracks present | A, B, C, Q, D |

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

**Max healthy context:** 256K (256,000 tokens; healthy = ok, peak wired <= 49.0 GB, 0 swap, 0 panics)

| Depth | Prompt tokens | Healthy | Recall | Cold TTFT | Cold prefill tok/s | Warm TTFT | Warm decode tok/s | Decode retention vs 64K | Peak wired GB | Min free GB | Swap MB | Pressure |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 64K | 76062 | yes | 3/3 | 30.09 s | 2528 | 0.89 s | 53.2 | 100.0% | 39.1 | 0.1 | 0 | normal |
| 128K | 128573 | yes | 3/3 | 52.17 s | 2464 | 1.34 s | 48.3 | 90.8% | 42.2 | 0.2 | 0 | normal |
| 200K | 200705 | yes | 3/3 | 90.19 s | 2225 | 2.15 s | 31.1 | 58.3% | 44.5 | 0.1 | 0 | soft |
| 256K | 256367 | yes | 3/3 | 128.64 s | 1993 | 3.36 s | 24.8 | 46.6% | 48.1 | 0.1 | 0 | soft |
| 300K | 0 | no | 0/3 | 0.00 s | 0 | n/a | n/a | n/a | 0.0 | 0.0 | 0 | normal |

## Quality & FrontierCode Reliability (Track C)

| Metric | Value |
|---|---|
| Pass@1 (95% bootstrap CI) | 76.2% [63.7%, 87.5%] |
| Pass^2 (all 2 trials) | 67.5% |
| Pass@2 (any of 2) | 85.0% |
| Trials per task | 2 |
| Tasks passed | 34/40 |
| Blocker pass rate | 78.8% |
| Reverse-test pass rate | 76.4% |
| First-try pass rate | 66.2% |
| Schema violation rate | 0.96% |
| Median tokens to solution | 14,019 |

## Quantization Fidelity & Logit Calibration (Track Q)

| Metric | Value |
|---|---|
| Greedy exact-match (T=0.0) | 38/40 (95.0%) |
| Domain exact-match | code: 100%, math: 80%, multihop: 100%, schema: 100% |
| KL divergence vs ref | 0.04602 |
| Top-1 logit agreement | 100.0% |
| Mean NLL vs ref top-1 | 0.1122 |
| Logprobs probes | 20 (logprobs=yes) |

## Joint Subagent × Context Envelope (Track D)

| Mode | Prefix | Sessions | In-flight | Context | OK | Zone | Hot evictions | SSD loads | R1 TTFT p50 | R2 TTFT p50 | R2 TTFT p95 | R2 cached | Peak wired GB | Swap MB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| burst | shared | 2 | 2 | 32K | 4/4 | ssd_spill | 0 | 10 | 19.47 s | 0.97 s | 1.04 s | 99.8% | 40.5 | 0 |
| burst | shared | 2 | 2 | 64K | 4/4 | ssd_spill | 0 | 16 | 37.83 s | 1.16 s | 1.24 s | 99.9% | 41.0 | 0 |
| burst | shared | 2 | 2 | 128K | 4/4 | throttled | 0 | 32 | 79.83 s | 2.09 s | 2.58 s | 99.9% | 46.3 | 0 |
| burst | shared | 2 | 2 | 256K | 1/4 | rejected | 0 | 31 | 124.37 s | 0.00 s | 0.00 s | 0.0% | 46.4 | 0 |
| burst | shared | 4 | 4 | 32K | 8/8 | ssd_spill | 0 | 18 | 52.05 s | 1.31 s | 4.48 s | 93.5% | 42.9 | 0 |
| burst | shared | 4 | 4 | 64K | 8/8 | throttled | 0 | 31 | 92.98 s | 5.10 s | 5.46 s | 96.9% | 45.4 | 0 |
| burst | shared | 4 | 4 | 128K | 8/8 | throttled | 0 | 63 | 287.60 s | 7.84 s | 10.86 s | 98.9% | 47.3 | 0 |
| burst | shared | 4 | 4 | 256K | 2/8 | rejected | 0 | 31 | 123.70 s | 3.68 s | 3.68 s | 100.0% | 46.9 | 0 |
| burst | shared | 8 | 8 | 32K | 0/16 | rejected | 0 | 0 | 0.00 s | 0.00 s | 0.00 s | 0.0% | 36.3 | 0 |
| staggered | independent | 8 | 1 | 32K | 16/16 | throttled | 7 | 72 | 29.17 s | 0.73 s | 1.27 s | 99.9% | 41.9 | 0 |
| staggered | independent | 8 | 1 | 64K | 8/16 | rejected | 0 | 18 | 63.26 s | 0.00 s | 0.00 s | 0.0% | 45.1 | 0 |
| staggered | independent | 8 | 2 | 32K | 16/16 | throttled | 40 | 72 | 57.02 s | 1.85 s | 2.59 s | 99.9% | 41.8 | 0 |
| staggered | independent | 8 | 2 | 64K | 12/16 | rejected | 80 | 107 | 124.92 s | 4.21 s | 5.02 s | 100.0% | 45.2 | 0 |

## Per-Category Pass Rate

| Category | Trials | Passed | Pass rate |
|---|---|---|---|
| algo_precision | 8 | 4 | 50.0% |
| bugfix_reverse | 8 | 6 | 75.0% |
| concurrency_races | 8 | 6 | 75.0% |
| long_context_debug | 8 | 7 | 87.5% |
| multi_hop_synthesis | 8 | 6 | 75.0% |
| patch_scope | 8 | 8 | 100.0% |
| security_hardening | 8 | 7 | 87.5% |
| spec_synthesis | 8 | 1 | 12.5% |
| terminal_ops | 8 | 8 | 100.0% |
| tool_restraint | 8 | 8 | 100.0% |

## Failure Taxonomy

| Class | Trials | Share |
|---|---|---|
| passed | 61 | 76.2% |
| execution | 5 | 6.2% |
| coherence | 0 | 0.0% |
| verification | 14 | 17.5% |
| infrastructure | 0 | 0.0% |

## Latency & Throughput Tails

| Metric | Value |
|---|---|
| Agentic TTFT p50 (median over trials) | 0.54 s |
| Agentic TTFT p95 (worst trial) | 2.95 s |
| Decode tok/s median | 84.3 |
| Decode tok/s p95-low (worst trial) | 58.1 |
| Median trial wall time | 206 s |
| Turn-2 TTFT p99 (worst N) | 4.52 s |
| Peak aggregate decode tok/s | 73.9 |
| Warm TTFT p50 (card) | 0.55 s |
| Cold TTFT @64K | 30.09 s |
| Cold prefill @64K | 2528 tok/s |
| KV prefix-cache hit | 95.0% |
| Decode retention @ max healthy ctx | 46.6% |

## Memory, Swap & Panic Health

| Invariant | Observed | Status |
|---|---|---|
| Peak wired memory | 48.09 GB | PASS |
| Metal wired cap headroom | 3.91 GB | PASS |
| Swap growth (sum over runs) | 0 MB | PASS |
| Kernel panics | 0 | PASS |

## Composite Efficiency

| Metric | Value |
|---|---|
| Quality per GB (Pass@1 pp / peak wired GB) | 1.586 |
| Solved tasks per hour | 10.01 |
| Median tokens to solution | 14,019 |

## Verdict

Strong (76.2% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 256K context.
