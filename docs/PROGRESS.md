# M5-Bench Progress & Milestone Log

| Milestone | Scope | Key Verification | Status |
|---|---|---|---|
| `v0.1.0` | Repo scaffold, Harbor-compatible native macOS harness, Track A/B/C runners, 20 original tasks, Model Card & HTML/chart reporting | `pytest` (`72/72` passed including `20/20` `Oracle=1` & `Nop=0`), independent critic audit, parity gate | **DONE** |
| `v1.0.0` | Full 4-quant Qwen4-35B-A3B empirical sweep (`oQ4e`/`oQ5e`/`oQ6e`/`oQ8e`), Model Cards, Leaderboard, Paper (`PAPER.md` + `docs/paper.tex`) | `PARITY: OK`, `0 MB` swap, `0` kernel panics, numeric Critic verified; winner `oQ4e` (`10/20` Pass@1, `96.8 tok/s`, `300K` ctx, `8` subagents @ `8GB`) | **DONE** |
