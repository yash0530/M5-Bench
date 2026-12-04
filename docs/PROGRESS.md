# M5-Bench Progress & Milestone Log

| Milestone | Scope | Key Verification | Status |
|---|---|---|---|
| `v0.1.0` | Repo scaffold, Harbor-compatible native macOS harness, Track A/B/C runners, 20 original tasks, Model Card & HTML/chart reporting | `pytest` (`72/72` passed including `20/20` `Oracle=1` & `Nop=0`), independent critic audit, parity gate | **DONE** |
| `v1.0.0` | Full 4-quant Qwen4-35B-A3B empirical sweep (`oQ4e`/`oQ5e`/`oQ6e`/`oQ8e`), Model Cards, Leaderboard, Paper (`PAPER.md` + `docs/paper.tex`) | Strict Mac health invariants (`0 MB` swap, `0` kernel panics, single-server serialized runs) | **PENDING** |
