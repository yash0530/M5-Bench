# M5-Bench Model Card: `qwen4-35b-a3b-oq5e`

_Generated 2026-12-06 10:53 UTC by `m5bench report`._

> **Verdict:** Strong (75.0% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 256K context.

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
| Tracks present | A, B, C, Q, D |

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

**Max healthy context:** 256K (256,000 tokens; healthy = ok, peak wired <= 49.0 GB, 0 swap, 0 panics)

| Depth | Prompt tokens | Healthy | Recall | Cold TTFT | Cold prefill tok/s | Warm TTFT | Warm decode tok/s | Decode retention vs 64K | Peak wired GB | Min free GB | Swap MB | Pressure |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 64K | 76062 | yes | 3/3 | 30.62 s | 2484 | 0.90 s | 52.3 | 100.0% | 36.2 | 0.1 | 0 | normal |
| 128K | 128573 | yes | 3/3 | 52.85 s | 2433 | 1.35 s | 43.2 | 82.5% | 38.2 | 0.1 | 0 | normal |
| 200K | 200705 | yes | 3/3 | 89.12 s | 2252 | 2.41 s | 38.9 | 74.3% | 42.0 | 0.1 | 0 | normal |
| 256K | 256367 | yes | 3/3 | 121.86 s | 2104 | 2.77 s | 25.9 | 49.6% | 43.4 | 0.1 | 0 | normal |
| 300K | 300426 | no | 3/3 | 147.33 s | 2039 | n/a | n/a | n/a | 49.4 | 0.1 | 0 | hard |

## Quality & FrontierCode Reliability (Track C)

| Metric | Value |
|---|---|
| Pass@1 (95% bootstrap CI) | 75.0% [63.7%, 85.0%] |
| Pass^2 (all 2 trials) | 60.0% |
| Pass@2 (any of 2) | 90.0% |
| Trials per task | 2 |
| Tasks passed | 36/40 |
| Blocker pass rate | 77.5% |
| Reverse-test pass rate | 78.2% |
| First-try pass rate | 62.5% |
| Schema violation rate | 1.11% |
| Median tokens to solution | 12,623 |

## Quantization Fidelity & Logit Calibration (Track Q)

| Metric | Value |
|---|---|
| Greedy exact-match (T=0.0) | 39/40 (97.5%) |
| Domain exact-match | code: 100%, math: 90%, multihop: 100%, schema: 100% |
| KL divergence vs ref | 0.09268 |
| Top-1 logit agreement | 95.0% |
| Mean NLL vs ref top-1 | 0.1507 |
| Logprobs probes | 20 (logprobs=yes) |

## Joint Subagent × Context Envelope (Track D)

| Mode | Prefix | Sessions | In-flight | Context | OK | Zone | Hot evictions | SSD loads | R1 TTFT p50 | R2 TTFT p50 | R2 TTFT p95 | R2 cached | Peak wired GB | Swap MB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| burst | shared | 2 | 2 | 32K | 4/4 | ssd_spill | 0 | 10 | 18.42 s | 0.93 s | 1.00 s | 99.8% | 36.0 | 0 |
| burst | shared | 2 | 2 | 64K | 4/4 | ssd_spill | 0 | 16 | 36.51 s | 1.15 s | 1.23 s | 99.9% | 36.8 | 0 |
| burst | shared | 2 | 2 | 128K | 4/4 | throttled | 0 | 32 | 75.82 s | 1.82 s | 2.00 s | 99.9% | 43.4 | 0 |
| burst | shared | 2 | 2 | 256K | 2/4 | unsafe | 0 | 62 | 168.68 s | 0.00 s | 0.00 s | 0.0% | 47.8 | 250 |
| burst | shared | 4 | 4 | 32K | 8/8 | ssd_spill | 0 | 18 | 48.24 s | 4.43 s | 4.66 s | 93.4% | 39.8 | 0 |
| burst | shared | 4 | 4 | 64K | 8/8 | ssd_spill | 0 | 31 | 96.66 s | 4.80 s | 5.37 s | 96.9% | 40.8 | 0 |
| burst | shared | 4 | 4 | 128K | 8/8 | throttled | 0 | 62 | 204.59 s | 7.39 s | 9.21 s | 97.9% | 44.2 | 0 |
| burst | shared | 4 | 4 | 256K | 1/8 | rejected | 0 | 0 | 113.97 s | 0.00 s | 0.00 s | 0.0% | 47.7 | 0 |
| burst | shared | 8 | 8 | 32K | 0/16 | rejected | 0 | 0 | 0.00 s | 0.00 s | 0.00 s | 0.0% | 40.3 | 0 |
| staggered | independent | 8 | 1 | 32K | 16/16 | throttled | 102 | 72 | 26.67 s | 1.02 s | 1.45 s | 99.9% | 37.8 | 0 |
| staggered | independent | 8 | 1 | 64K | 8/16 | rejected | 0 | 18 | 58.51 s | 0.00 s | 0.00 s | 0.0% | 41.0 | 0 |
| staggered | independent | 8 | 2 | 32K | 16/16 | throttled | 59 | 72 | 54.83 s | 1.58 s | 2.68 s | 99.9% | 39.2 | 0 |
| staggered | independent | 8 | 2 | 64K | 16/16 | throttled | 115 | 142 | 117.89 s | 3.29 s | 4.53 s | 100.0% | 43.2 | 0 |
| staggered | independent | 8 | 2 | 128K | 2/16 | rejected | 24 | 70 | 131.22 s | 0.00 s | 0.00 s | 0.0% | 46.4 | 0 |

## Per-Category Pass Rate

| Category | Trials | Passed | Pass rate |
|---|---|---|---|
| algo_precision | 8 | 6 | 75.0% |
| bugfix_reverse | 8 | 5 | 62.5% |
| concurrency_races | 8 | 7 | 87.5% |
| long_context_debug | 8 | 7 | 87.5% |
| multi_hop_synthesis | 8 | 6 | 75.0% |
| patch_scope | 8 | 7 | 87.5% |
| security_hardening | 8 | 4 | 50.0% |
| spec_synthesis | 8 | 3 | 37.5% |
| terminal_ops | 8 | 7 | 87.5% |
| tool_restraint | 8 | 8 | 100.0% |

## Failure Taxonomy

| Class | Trials | Share |
|---|---|---|
| passed | 60 | 75.0% |
| execution | 8 | 10.0% |
| coherence | 1 | 1.2% |
| verification | 11 | 13.8% |
| infrastructure | 0 | 0.0% |

## Latency & Throughput Tails

| Metric | Value |
|---|---|
| Agentic TTFT p50 (median over trials) | 0.52 s |
| Agentic TTFT p95 (worst trial) | 2.53 s |
| Decode tok/s median | 87.9 |
| Decode tok/s p95-low (worst trial) | 63.0 |
| Median trial wall time | 197 s |
| Turn-2 TTFT p99 (worst N) | 4.32 s |
| Peak aggregate decode tok/s | 82.9 |
| Warm TTFT p50 (card) | 0.52 s |
| Cold TTFT @64K | 30.62 s |
| Cold prefill @64K | 2484 tok/s |
| KV prefix-cache hit | 95.2% |
| Decode retention @ max healthy ctx | 49.6% |

## Memory, Swap & Panic Health

| Invariant | Observed | Status |
|---|---|---|
| Peak wired memory | 44.19 GB | PASS |
| Metal wired cap headroom | 7.81 GB | PASS |
| Swap growth (sum over runs) | 0 MB | PASS |
| Kernel panics | 0 | PASS |

## Composite Efficiency

| Metric | Value |
|---|---|
| Quality per GB (Pass@1 pp / peak wired GB) | 1.697 |
| Solved tasks per hour | 10.87 |
| Median tokens to solution | 12,623 |

## Verdict

Strong (75.0% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 256K context.
