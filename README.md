# M5-Bench

**An Apple-Silicon benchmark for local coding agents. It measures how well a model solves verified agentic tasks, and how many subagents and how much context your Mac can sustain before it degrades.**

M5-Bench combines a Terminal-Bench 2.0–style task suite (with FrontierCode 2.0 verification) with low-level oMLX telemetry: KV-cache purges, wired memory, swap and kernel panics. Each model gets one publishable **Model Card**, and the reporter answers one question: *which configuration should I run on this machine?*

> Status: **`v1.0.0` published** — 4-quant Qwen4-35B-A3B empirical sweep (`oQ4e`/`oQ5e`/`oQ6e`/`oQ8e`) complete (`PARITY: OK`, `0 MB` swap, `0` kernel panics). Read **[`PAPER.md`](PAPER.md)** ([LaTeX](docs/paper.tex)), **[`results/LEADERBOARD.md`](results/LEADERBOARD.md)**, and **[`results/REPORT.html`](results/REPORT.html)** (`docs/PROGRESS.md`).

---

## Why M5-Bench?

Existing coding-agent leaderboards measure quality on datacenter GPUs. On a 64 GB unified-memory Mac, quality is only one part of the decision:

- **Quantization changes quality.** 4-, 5-, 6- and 8-bit builds of the same model differ in pass rate *and* in how much memory remains for KV cache.
- **Concurrency is limited by the KV cache.** Parallel subagents each hold a non-deduplicated live KV copy. Beyond some N, the hot cache starts evicting, and every turn pays a cold prefill.
- **Context depth is limited by machine health.** Close to the ~50 GiB Metal wired cap, you get swap, memory-pressure stalls or a kernel panic.

M5-Bench measures all three in one serialized run and enforces **zero swap / zero panic** invariants, so published numbers come from a healthy machine.

## Architecture

| Track | What it measures | Key outputs |
|---|---|---|
| **A: Concurrency & Cache-Purge** | Sweeps N concurrent subagents × hot-cache size. Tracks hot-cache evictions, SSD reloads, Turn-2 TTFT tails, aggregate decode and MTP auto-parking. | `max_subagents_no_purge` |
| **B: Context Health** | Sweeps context depth from 8K to 256K+. Measures cold prefill, warm decode retention, needle recall, peak wired memory and swap. | `max_healthy_ctx_tokens` |
| **C: Agentic Quality** | 20 Harbor-format terminal tasks scored by FrontierCode verification layers (blockers, reverse-classical tests, regression, diff scope) with a failure taxonomy. | Pass@1, blocker / reverse / first-try rates |
| **D: Reporting** | Aggregates A–C with a hardware snapshot into Model Cards, a leaderboard, charts and an HTML report. | `results/` |

Full definitions are in [`docs/METHODOLOGY.md`](docs/METHODOLOGY.md).

## Quick start

```bash
git clone https://github.com/yash0530/M5-Bench.git
cd M5-Bench
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 1. Pre-flight: hardware snapshot, single-server check, memory/swap baseline
m5bench doctor --model models/qwen4-35b-a3b-oq6e.toml

# 2. Run Tracks A, B and C for a model
m5bench run --model models/qwen4-35b-a3b-oq6e.toml

# 3. Build Model Cards, LEADERBOARD.md, charts and REPORT.html from all results
m5bench report
```

The reporter can also be called directly:

```bash
python -m m5bench.report --models-dir models --results-dir results
```

```python
from pathlib import Path
from m5bench.report import generate_all_reports

cards = generate_all_reports(Path("models"), Path("results"))
```

Partial results are fine. A model with only Track A/B data still gets a card, and its quality fields show `n/a` until Track C finishes.

## Benchmark a new model release in one command

```bash
cp models/TEMPLATE.toml models/my-new-model.toml   # edit id, repo_id, model_path, quant, sampling
m5bench doctor --model models/my-new-model.toml && m5bench run --model models/my-new-model.toml && m5bench report
```

The step-by-step onboarding checklist is in [Methodology §7](docs/METHODOLOGY.md#7-model-onboarding-benchmarking-a-new-release).

## Task suite

20 original tasks in 5 categories (4 each). Every task satisfies the **Oracle = 1 / Nop = 0** invariant: the reference solution scores 1.0 and doing nothing scores 0.0.

| Category | Tasks | Exercises |
|---|---|---|
| `bugfix_reverse` | 4 | Reproduce and fix a bug + write regression tests; reverse-classical verification proves the test fails on base |
| `patch_scope` | 4 | Tight surgical fixes/features under strict git-diff scope blockers and protected files |
| `terminal_ops` | 4 | Broken build matrices, `git bisect` archaeology, log stream pipelines, and SQLite WAL recovery |
| `long_context_debug` | 4 | Cross-file debugging across 18K–28K token multi-module repositories |
| `tool_restraint` | 4 | Multi-tool precision, exact JSON/CLI contracts, and strict negative-constraint adherence |

Each task lives in `tasks/<category>/<task_id>/` (`task.toml`, `instruction.md`, `workspace/`, hidden `tests/`, `solution/`). Categories are read from `task.toml`, and the reports pick up new categories automatically.

## Results

| Artifact | Description |
|---|---|
| [`results/LEADERBOARD.md`](results/LEADERBOARD.md) | Cross-model ranking and **Recommended Config on M5 Pro 64 GB** *(populated after the v1.0.0 sweep)* |
| `results/cards/<model_id>.md` | Per-model Model Card: provenance, concurrency envelope, context envelope, quality, latency tails, health, efficiency, verdict |
| `results/charts/*.png / *.svg` | Pareto (quality vs memory), concurrency/cache-purge, context health envelope, failure taxonomy |
| `results/REPORT.html` | Self-contained report with embedded charts, readable in light and dark mode |
| [`PAPER.md`](PAPER.md) | Write-up of the 4-quant Qwen4-35B-A3B study *(coming with v1.0.0)* |

## Repository layout

```
m5bench/        schema.py (typed records) · cli.py · report.py (cards, leaderboard, charts, HTML)
models/         <model_id>.toml specs + TEMPLATE.toml
tasks/          20 Harbor-format tasks
results/        per-model JSON + generated reports
docs/           METHODOLOGY.md · PROGRESS.md
tests/          pytest suite
```

## Running the tests

```bash
PYTHONPATH=. pytest -v
```

## License

MIT. See [`LICENSE`](LICENSE).
