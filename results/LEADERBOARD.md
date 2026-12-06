# M5-Bench Leaderboard

_Generated 2026-12-06 10:53 UTC. Hardware: chip=Apple M5 Pro, memory_gb=64.0, os_version=27.2.1._

Sorted by Pass@1 (desc), then warm TTFT (asc), decode tok/s (desc), peak wired GB (asc). Models missing Track C are ranked after fully evaluated models.

| # | Model | Quant | Pass@1 | Tasks | Pass^k | Greedy Q | KL vs ref | Blockers | Reverse | Warm TTFT p50 | Decode tok/s | Peak wired GB | Max subagents | Healthy ctx | Quality/GB | Health | Tracks |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | qwen4-35b-a3b-oq4e | oQ4e-mtp | 76.2% | 36/40 | 62.5% | 95.0% | 0.3212 | 77.5% | 74.6% | 0.48 s | 91.6 | 44.7 | 6 | 300K | 1.705 | OK | ABCQD |
| 2 | qwen4-35b-a3b-oq6e | oQ6e-mtp | 76.2% | 34/40 | 67.5% | 95.0% | 0.0460 | 78.8% | 76.4% | 0.55 s | 84.3 | 48.1 | 6 | 256K | 1.586 | OK | ABCQD |
| 3 | qwen4-35b-a3b-oq5e | oQ5e-mtp | 75.0% | 36/40 | 60.0% | 97.5% | 0.0927 | 77.5% | 78.2% | 0.52 s | 87.9 | 44.2 | 6 | 256K | 1.697 | OK | ABCQD |
| 4 | qwen4-35b-a3b-oq8e | oQ8e-mtp | 66.2% | 31/40 | 55.0% | 97.5% | 0.0000 | 68.8% | 69.6% | 0.60 s | 76.2 | 48.0 | 1 | 64K | 1.379 | OK | ABCQD |

## Recommended Config on M5 Pro 64 GB

**Recommended: `qwen4-35b-a3b-oq4e`** (oQ4e-mtp, 4.96 bpw on omlx).

- Quality: Pass@1 76.2% (blockers 77.5%, reverse tests 74.6%).
- Memory: peak wired 44.73 GB (resident weights 22.40 GB), swap 47 MB, panics 0.
- Runtime: `hot_cache_max_size = "8GB"`, run up to **8** concurrent subagents without hot-cache purge, keep context <= **300K**, `memory_guard_gb = 46`, MTP enabled (auto-parks under batch load).
- Latency: warm TTFT p50 0.48 s, decode 91.6 tok/s.

Alternatives:
- Leanest healthy footprint: `qwen4-35b-a3b-oq5e` (44.19 GB peak wired).

## Charts

![pareto_quality_vs_memory](charts/pareto_quality_vs_memory.png)

![concurrency_cache_purge](charts/concurrency_cache_purge.png)

![context_health_envelope](charts/context_health_envelope.png)

![agentic_failure_taxonomy](charts/agentic_failure_taxonomy.png)

![quant_fidelity_and_reliability](charts/quant_fidelity_and_reliability.png)

![joint_subagent_context_envelope](charts/joint_subagent_context_envelope.png)

## Model Cards

- [`qwen4-35b-a3b-oq4e`](cards/qwen4-35b-a3b-oq4e.md): Strong (76.2% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 300K context.
- [`qwen4-35b-a3b-oq6e`](cards/qwen4-35b-a3b-oq6e.md): Strong (76.2% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 256K context.
- [`qwen4-35b-a3b-oq5e`](cards/qwen4-35b-a3b-oq5e.md): Strong (75.0% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 256K context.
- [`qwen4-35b-a3b-oq8e`](cards/qwen4-35b-a3b-oq8e.md): Capable (66.2% Pass@1) | HEALTHY | 1 purge-free subagents, healthy to 64K context.
