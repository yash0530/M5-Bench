# M5-Bench Model Card: `qwen4-35b-a3b-oq4e`

_Generated 2026-12-06 10:53 UTC by `m5bench report`._

> **Verdict:** Strong (76.2% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 300K context.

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
| Tracks present | A, B, C, Q, D |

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

**Max healthy context:** 300K (300,000 tokens; healthy = ok, peak wired <= 49.0 GB, 0 swap, 0 panics)

| Depth | Prompt tokens | Healthy | Recall | Cold TTFT | Cold prefill tok/s | Warm TTFT | Warm decode tok/s | Decode retention vs 64K | Peak wired GB | Min free GB | Swap MB | Pressure |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 64K | 76062 | yes | 3/3 | 26.89 s | 2829 | 0.90 s | 56.7 | 100.0% | 31.8 | 0.1 | 0 | normal |
| 128K | 128573 | yes | 3/3 | 49.40 s | 2603 | 1.38 s | 45.6 | 80.5% | 34.0 | 0.1 | 0 | normal |
| 200K | 200705 | yes | 3/3 | 83.44 s | 2405 | 1.94 s | 32.8 | 57.9% | 38.2 | 0.1 | 0 | normal |
| 256K | 256367 | yes | 3/3 | 109.69 s | 2337 | 2.45 s | 33.9 | 59.8% | 40.4 | 0.1 | 0 | normal |
| 300K | 300426 | yes | 3/3 | 133.74 s | 2246 | 3.18 s | 22.6 | 39.8% | 44.2 | 0.1 | 0 | normal |
| 358K | 0 | no | 0/3 | 0.00 s | 0 | n/a | n/a | n/a | 0.0 | 0.0 | 0 | normal |

## Quality & FrontierCode Reliability (Track C)

| Metric | Value |
|---|---|
| Pass@1 (95% bootstrap CI) | 76.2% [65.0%, 86.2%] |
| Pass^2 (all 2 trials) | 62.5% |
| Pass@2 (any of 2) | 90.0% |
| Trials per task | 2 |
| Tasks passed | 36/40 |
| Blocker pass rate | 77.5% |
| Reverse-test pass rate | 74.6% |
| First-try pass rate | 67.5% |
| Schema violation rate | 1.15% |
| Median tokens to solution | 14,784 |

## Quantization Fidelity & Logit Calibration (Track Q)

| Metric | Value |
|---|---|
| Greedy exact-match (T=0.0) | 38/40 (95.0%) |
| Domain exact-match | code: 100%, math: 80%, multihop: 100%, schema: 100% |
| KL divergence vs ref | 0.32120 |
| Top-1 logit agreement | 90.0% |
| Mean NLL vs ref top-1 | 0.5127 |
| Logprobs probes | 20 (logprobs=yes) |

## Joint Subagent × Context Envelope (Track D)

| Mode | Prefix | Sessions | In-flight | Context | OK | Zone | Hot evictions | SSD loads | R1 TTFT p50 | R2 TTFT p50 | R2 TTFT p95 | R2 cached | Peak wired GB | Swap MB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| burst | shared | 2 | 2 | 32K | 4/4 | ssd_spill | 0 | 10 | 17.46 s | 0.91 s | 0.98 s | 99.8% | 32.8 | 0 |
| burst | shared | 2 | 2 | 64K | 4/4 | ssd_spill | 0 | 16 | 33.93 s | 1.13 s | 1.22 s | 99.9% | 36.2 | 0 |
| burst | shared | 2 | 2 | 128K | 4/4 | ssd_spill | 0 | 32 | 70.48 s | 1.90 s | 2.20 s | 99.9% | 40.1 | 0 |
| burst | shared | 2 | 2 | 256K | 4/4 | throttled | 2 | 62 | 161.09 s | 5.27 s | 5.74 s | 100.0% | 44.7 | 0 |
| burst | shared | 4 | 4 | 32K | 8/8 | ssd_spill | 0 | 18 | 44.28 s | 1.85 s | 4.02 s | 93.4% | 36.7 | 0 |
| burst | shared | 4 | 4 | 64K | 8/8 | ssd_spill | 0 | 31 | 85.68 s | 5.04 s | 5.42 s | 96.9% | 37.5 | 0 |
| burst | shared | 4 | 4 | 128K | 8/8 | throttled | 0 | 63 | 186.58 s | 5.90 s | 6.67 s | 98.9% | 44.6 | 0 |
| burst | shared | 4 | 4 | 256K | 1/8 | rejected | 0 | 0 | 105.49 s | 0.00 s | 0.00 s | 0.0% | 48.3 | 0 |
| burst | shared | 8 | 8 | 32K | 16/16 | ssd_spill | 0 | 32 | 80.55 s | 11.04 s | 13.71 s | 87.1% | 40.6 | 0 |
| burst | shared | 8 | 8 | 64K | 16/16 | throttled | 0 | 61 | 160.50 s | 8.10 s | 11.90 s | 95.4% | 42.7 | 0 |
| burst | shared | 8 | 8 | 128K | 1/16 | rejected | 16 | 0 | 46.83 s | 0.00 s | 0.00 s | 0.0% | 48.4 | 0 |
| staggered | independent | 8 | 1 | 32K | 16/16 | ssd_spill | 102 | 72 | 24.36 s | 1.05 s | 1.23 s | 99.9% | 43.9 | 0 |
| staggered | independent | 8 | 1 | 64K | 16/16 | throttled | 244 | 142 | 53.23 s | 1.81 s | 2.34 s | 100.0% | 37.7 | 0 |
| staggered | independent | 8 | 1 | 128K | 1/16 | rejected | 0 | 0 | 123.75 s | 0.00 s | 0.00 s | 0.0% | 42.5 | 0 |
| staggered | independent | 8 | 2 | 32K | 16/16 | ssd_spill | 110 | 72 | 49.38 s | 2.20 s | 2.43 s | 99.9% | 38.1 | 0 |
| staggered | independent | 8 | 2 | 64K | 16/16 | throttled | 173 | 142 | 108.06 s | 3.99 s | 5.60 s | 99.9% | 40.2 | 0 |
| staggered | independent | 8 | 2 | 128K | 1/16 | unsafe | 0 | 0 | 121.98 s | 0.00 s | 0.00 s | 0.0% | 55.0 | 866 |

## Per-Category Pass Rate

| Category | Trials | Passed | Pass rate |
|---|---|---|---|
| algo_precision | 8 | 5 | 62.5% |
| bugfix_reverse | 8 | 7 | 87.5% |
| concurrency_races | 8 | 6 | 75.0% |
| long_context_debug | 8 | 6 | 75.0% |
| multi_hop_synthesis | 8 | 6 | 75.0% |
| patch_scope | 8 | 8 | 100.0% |
| security_hardening | 8 | 6 | 75.0% |
| spec_synthesis | 8 | 4 | 50.0% |
| terminal_ops | 8 | 7 | 87.5% |
| tool_restraint | 8 | 6 | 75.0% |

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
| Agentic TTFT p50 (median over trials) | 0.48 s |
| Agentic TTFT p95 (worst trial) | 7.07 s |
| Decode tok/s median | 91.6 |
| Decode tok/s p95-low (worst trial) | 65.8 |
| Median trial wall time | 218 s |
| Turn-2 TTFT p99 (worst N) | 4.05 s |
| Peak aggregate decode tok/s | 85.3 |
| Warm TTFT p50 (card) | 0.48 s |
| Cold TTFT @64K | 26.89 s |
| Cold prefill @64K | 2829 tok/s |
| KV prefix-cache hit | 94.8% |
| Decode retention @ max healthy ctx | 39.8% |

## Memory, Swap & Panic Health

| Invariant | Observed | Status |
|---|---|---|
| Peak wired memory | 44.73 GB | PASS |
| Metal wired cap headroom | 7.27 GB | PASS |
| Swap growth (sum over runs) | 47 MB | PASS |
| Kernel panics | 0 | PASS |

## Composite Efficiency

| Metric | Value |
|---|---|
| Quality per GB (Pass@1 pp / peak wired GB) | 1.705 |
| Solved tasks per hour | 9.95 |
| Median tokens to solution | 14,784 |

## Verdict

Strong (76.2% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 300K context.
