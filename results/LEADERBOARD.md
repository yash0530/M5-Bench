# M5-Bench Leaderboard

_Generated 2026-12-05 03:50 UTC. Hardware: chip=Apple M5 Pro, memory_gb=64.0, os_version=27.2.1._

Sorted by Pass@1 (desc), then warm TTFT (asc), decode tok/s (desc), peak wired GB (asc). Models missing Track C are ranked after fully evaluated models.

| # | Model | Quant | Pass@1 | Tasks | Blockers | Reverse | Warm TTFT p50 | Decode tok/s | Peak wired GB | Max subagents | Healthy ctx | Quality/GB | Health | Tracks |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | qwen4-35b-a3b-oq4e | oQ4e-mtp | 50.0% | 10/20 | 60.0% | 12.5% | 0.53 s | 96.8 | 45.1 | 6 | 300K | 1.107 | OK | ABC |
| 2 | qwen4-35b-a3b-oq5e | oQ5e-mtp | 50.0% | 10/20 | 65.0% | 14.3% | 0.61 s | 90.5 | 43.7 | 6 | 256K | 1.143 | OK | ABC |
| 3 | qwen4-35b-a3b-oq6e | oQ6e-mtp | 45.0% | 9/20 | 50.0% | 12.5% | 0.67 s | 85.7 | 44.8 | 6 | 200K | 1.005 | OK | ABC |
| 4 | qwen4-35b-a3b-oq8e | oQ8e-mtp | 45.0% | 9/20 | 60.0% | 0.0% | 0.73 s | 77.0 | 48.0 | 1 | 64K | 0.936 | FAIL | ABC |

## Recommended Config on M5 Pro 64 GB

**Recommended: `qwen4-35b-a3b-oq4e`** (oQ4e-mtp, 4.96 bpw on omlx).

- Quality: Pass@1 50.0% (blockers 60.0%, reverse tests 12.5%).
- Memory: peak wired 45.15 GB (resident weights 22.40 GB), swap 0 MB, panics 0.
- Runtime: `hot_cache_max_size = "8GB"`, run up to **8** concurrent subagents without hot-cache purge, keep context <= **300K**, `memory_guard_gb = 46`, MTP enabled (auto-parks under batch load).
- Latency: warm TTFT p50 0.53 s, decode 96.8 tok/s.

Alternatives:
- Leanest healthy footprint: `qwen4-35b-a3b-oq5e` (43.73 GB peak wired).

Excluded (violated a health invariant): `qwen4-35b-a3b-oq8e`.

## Charts

![pareto_quality_vs_memory](charts/pareto_quality_vs_memory.png)

![concurrency_cache_purge](charts/concurrency_cache_purge.png)

![context_health_envelope](charts/context_health_envelope.png)

![agentic_failure_taxonomy](charts/agentic_failure_taxonomy.png)

## Model Cards

- [`qwen4-35b-a3b-oq4e`](cards/qwen4-35b-a3b-oq4e.md): Capable (50.0% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 300K context.
- [`qwen4-35b-a3b-oq5e`](cards/qwen4-35b-a3b-oq5e.md): Capable (50.0% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 256K context.
- [`qwen4-35b-a3b-oq6e`](cards/qwen4-35b-a3b-oq6e.md): Limited (45.0% Pass@1) | HEALTHY | 6 purge-free subagents, healthy to 200K context.
- [`qwen4-35b-a3b-oq8e`](cards/qwen4-35b-a3b-oq8e.md): Limited (45.0% Pass@1) | peak wired 48.0 GB exceeds 47.5 GB healthy threshold | 1 purge-free subagents, healthy to 64K context.
