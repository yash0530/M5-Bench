"""``m5bench`` command-line entry point.

Subcommands: doctor, concurrency, context, agentic, run, validate, report,
verify-tasks. Track runs are strictly serialized: one oMLX server, one model,
one track at a time.
"""
from __future__ import annotations

import argparse
import json
import sys
import warnings
from pathlib import Path
from typing import Any

from .schema import ModelSpec, write_json


def _csv(s: str | None) -> list[str]:
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def _csv_int(s: str | None) -> list[int]:
    out = []
    for x in _csv(s):
        x = x.lower()
        mult = 1000 if x.endswith("k") else 1
        out.append(int(float(x.rstrip("k")) * mult))
    return out


def resolve_model(arg: str, models_dir: Path = Path("models")) -> ModelSpec:
    p = Path(arg)
    if not p.suffix:
        p = models_dir / f"{arg}.toml"
    if not p.is_file():
        raise SystemExit(f"model spec not found: {arg} (looked at {p})")
    return ModelSpec.from_toml(p)


def _preflight(baseline_panics: int | None = None) -> int:
    """Health gate before a track; returns the panic baseline used."""
    from .hardware import HostHealthError, assert_healthy_host, panic_count

    base = panic_count() if baseline_panics is None else baseline_panics
    try:
        assert_healthy_host(baseline_panics=base)
    except HostHealthError as exc:
        raise SystemExit(f"host health gate failed: {exc}") from exc
    return base


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------


def cmd_doctor(args: argparse.Namespace) -> int:
    from .hardware import HostHealthError, assert_healthy_host, probe_hardware
    from .server import OMLX_CLI, port_is_free

    hw = probe_hardware()
    print(json.dumps(hw, indent=2))
    problems: list[str] = []
    print(f"\noMLX CLI: {OMLX_CLI} {'OK' if OMLX_CLI.exists() else 'MISSING'}")
    if not OMLX_CLI.exists():
        problems.append("oMLX CLI not installed")
    print(f"port {args.port}: {'free' if port_is_free(args.port) else 'IN USE'}")
    if not port_is_free(args.port):
        problems.append(f"port {args.port} in use")
    specs: list[ModelSpec] = []
    if getattr(args, "model", None):
        for m in args.model:
            try:
                specs.append(resolve_model(m, args.models_dir))
            except Exception as exc:  # noqa: BLE001
                print(f"model {m}: INVALID ({exc})")
                problems.append(f"{m} invalid")
    else:
        for toml in sorted(Path(args.models_dir).glob("*.toml")):
            if toml.stem.upper() == "TEMPLATE":
                continue
            try:
                specs.append(ModelSpec.from_toml(toml))
            except Exception as exc:  # noqa: BLE001
                print(f"model {toml.name}: INVALID ({exc})")
                problems.append(f"{toml.name} invalid")
                continue
    for spec in specs:
        present = spec.resolved_model_path().exists()
        print(f"model {spec.id}: {spec.resolved_model_path()} {'OK' if present else 'missing'}")
        if getattr(args, "model", None) and not present:
            problems.append(f"model weights missing: {spec.resolved_model_path()}")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            assert_healthy_host(baseline_panics=args.baseline_panics)
        except HostHealthError as exc:
            problems.append(str(exc))
    for w in caught:
        print(f"WARNING: {w.message}")
    if problems:
        print("\nDOCTOR: FAIL\n- " + "\n- ".join(problems))
        return 1
    print("\nDOCTOR: OK")
    return 0


def _concurrency(spec: ModelSpec, args: argparse.Namespace) -> Any:
    from .tracks.concurrency import ConcurrencyConfig, run_concurrency_track

    cfg = ConcurrencyConfig()
    if getattr(args, "ns", None):
        cfg.ns = _csv_int(args.ns)
    if getattr(args, "prefix_tokens", None):
        cfg.prefix_tokens = args.prefix_tokens
    if getattr(args, "suffix_tokens", None):
        cfg.suffix_tokens = args.suffix_tokens
    cfg.reasoning_effort = getattr(args, "reasoning_effort", None)
    return run_concurrency_track(spec, cfg, hot_cache_sizes=_csv(getattr(args, "hot_cache_sizes", None)) or None,
                                 port=args.port, results_root=args.results)


def _context(spec: ModelSpec, args: argparse.Namespace) -> Any:
    from .tracks.context import ContextConfig, run_context_track

    cfg = ContextConfig()
    if getattr(args, "depths", None):
        cfg.depths = _csv_int(args.depths)
    if getattr(args, "hard_stop_wired_gb", None) is not None:
        cfg.hard_stop_wired_gb = args.hard_stop_wired_gb
    if getattr(args, "context_reasoning_effort", None):
        cfg.reasoning_effort = args.context_reasoning_effort
    return run_context_track(spec, cfg, port=args.port, results_root=args.results)


def _agentic(spec: ModelSpec, args: argparse.Namespace) -> Any:
    from .tracks.agentic import AgenticConfig, run_agentic_track
    from .verifier import discover_tasks

    tasks = discover_tasks(args.tasks, _csv(getattr(args, "task_ids", None)) or None)
    if not tasks:
        raise SystemExit(f"no complete tasks found under {args.tasks}")
    cfg = AgenticConfig(trials=getattr(args, "trials", 1) or 1,
                        reasoning_effort=getattr(args, "reasoning_effort", None),
                        timeout_override_sec=getattr(args, "timeout_override", None),
                        max_turns_override=getattr(args, "max_turns_override", None),
                        keep_sandboxes=getattr(args, "keep_sandboxes", False),
                        resume=getattr(args, "resume", False))
    return run_agentic_track(spec, tasks, cfg, port=args.port, results_root=args.results)


def _fidelity(spec: ModelSpec, args: argparse.Namespace) -> Any:
    from .tracks.fidelity import FidelityConfig, run_fidelity_track

    cfg = FidelityConfig(reasoning_effort=getattr(args, "reasoning_effort", None) or "high")
    return run_fidelity_track(spec, cfg, port=args.port, results_root=args.results)


def _envelope(spec: ModelSpec, args: argparse.Namespace) -> Any:
    from .tracks.envelope import EnvelopeConfig, run_envelope_track

    cfg = EnvelopeConfig()
    if getattr(args, "burst_ns", None):
        cfg.burst_ns = _csv_int(args.burst_ns)
    if getattr(args, "contexts", None):
        cfg.contexts = _csv_int(args.contexts)
    if getattr(args, "staggered_in_flight", None):
        cfg.staggered_in_flight = _csv_int(args.staggered_in_flight)
    if getattr(args, "hot_cache_size", None):
        cfg.hot_cache_max_size = args.hot_cache_size
    if getattr(args, "ssd_cache_size", None):
        cfg.paged_ssd_cache_max_size = args.ssd_cache_size
    if getattr(args, "hard_stop_wired_gb", None) is not None:
        cfg.hard_stop_wired_gb = args.hard_stop_wired_gb
    if getattr(args, "envelope_reasoning_effort", None):
        cfg.reasoning_effort = args.envelope_reasoning_effort
    return run_envelope_track(spec, cfg, port=args.port, results_root=args.results)


def cmd_concurrency(args: argparse.Namespace) -> int:
    _preflight()
    _concurrency(resolve_model(args.model), args)
    return 0


def cmd_context(args: argparse.Namespace) -> int:
    _preflight()
    _context(resolve_model(args.model), args)
    return 0


def cmd_agentic(args: argparse.Namespace) -> int:
    _preflight()
    _agentic(resolve_model(args.model), args)
    return 0


def cmd_fidelity(args: argparse.Namespace) -> int:
    _preflight()
    _fidelity(resolve_model(args.model), args)
    return 0


def cmd_envelope(args: argparse.Namespace) -> int:
    _preflight()
    _envelope(resolve_model(args.model), args)
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Full serialized pipeline: per model → concurrency → context → fidelity → agentic."""
    from .hardware import probe_hardware
    from .schema import write_json

    skip = set(_csv(args.skip))
    baseline = _preflight()
    write_json(Path(args.results) / "hardware.json", probe_hardware())
    for m in args.model:
        spec = resolve_model(m)
        print(f"=== {spec.id} ===")
        for name, fn in (("concurrency", _concurrency), ("context", _context), ("fidelity", _fidelity), ("agentic", _agentic), ("envelope", _envelope)):
            if name in skip:
                continue
            _preflight(baseline)  # any new panic aborts the whole pipeline
            fn(spec, args)
    from .parity import check_parity

    rep = check_parity(args.results, [resolve_model(m).id for m in args.model])
    for issue in rep.issues:
        print(issue)
    return 0 if rep.ok else 1


def cmd_validate(args: argparse.Namespace) -> int:
    from .parity import check_parity

    rep = check_parity(args.results, _csv(args.models) or None)
    for issue in rep.issues:
        print(issue)
    write_json(Path(args.results) / "parity.json", rep.to_dict())
    print(f"PARITY: {'OK' if rep.ok else 'FAIL'} ({len(rep.errors)} errors, {len(rep.warnings)} warnings)")
    return 0 if rep.ok else 1


def cmd_report(args: argparse.Namespace, passthrough: list[str]) -> int:
    try:
        from . import report  # lazy: owned by the reporting module
    except ImportError as exc:
        print(f"m5bench.report is not available yet: {exc}", file=sys.stderr)
        return 2
    main = getattr(report, "main", None)
    if not callable(main):
        print("m5bench.report has no main(argv) entry point", file=sys.stderr)
        return 2
    rc = main(passthrough)
    return int(rc or 0)


def cmd_verify_tasks(args: argparse.Namespace) -> int:
    from .verifier import discover_tasks, run_oracle_and_nop

    tasks = discover_tasks(args.tasks, _csv(args.task_ids) or None)
    if not tasks:
        print(f"no complete tasks found under {args.tasks}")
        return 1
    rows = []
    for t in tasks:
        r = run_oracle_and_nop(t)
        rows.append(r)
        print(f"{'OK  ' if r['ok'] else 'FAIL'} {t.category}/{t.task_id}: Oracle={r['oracle_reward']:.2f} Nop={r['nop_reward']:.2f}")
        if not r["ok"] and args.verbose:
            print("  oracle stderr:", r["oracle_stderr_tail"])
            print("  nop stderr:", r["nop_stderr_tail"])
    n_ok = sum(r["ok"] for r in rows)
    print(f"\n{n_ok}/{len(rows)} tasks satisfy Oracle=1 & Nop=0")
    if args.json:
        write_json(args.json, rows)
    return 0 if n_ok == len(rows) else 1


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="m5bench", description="Apple-Silicon local agentic benchmark harness")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--port", type=int, default=8099)
        p.add_argument("--results", default="results")

    def conc_opts(p: argparse.ArgumentParser) -> None:
        p.add_argument("--ns", help="concurrency levels, e.g. 1,2,3,4,6,8")
        p.add_argument("--hot-cache-sizes", help="hot cache ablation, e.g. 2GB,8GB")
        p.add_argument("--prefix-tokens", type=int)
        p.add_argument("--suffix-tokens", type=int)

    def ctx_opts(p: argparse.ArgumentParser) -> None:
        p.add_argument("--depths", help="e.g. 64k,128k,200k")
        p.add_argument("--hard-stop-wired-gb", type=float, default=None)
        p.add_argument("--context-reasoning-effort", help="reasoning effort for Track B (default low)")

    def agent_opts(p: argparse.ArgumentParser) -> None:
        p.add_argument("--tasks", default="tasks")
        p.add_argument("--task-ids")
        p.add_argument("--trials", type=int, default=1)
        p.add_argument("--timeout-override", type=int, default=None)
        p.add_argument("--max-turns-override", type=int, default=None)
        p.add_argument("--keep-sandboxes", action="store_true")
        p.add_argument("--resume", action="store_true", help="resume from existing agentic.json checkpoint")

    def env_opts(p: argparse.ArgumentParser) -> None:
        p.add_argument("--burst-ns", help="burst N levels, e.g. 2,4,8")
        p.add_argument("--contexts", help="context depths, e.g. 32k,64k,128k,256k")
        p.add_argument("--staggered-in-flight", help="staggered max_in_flight values, e.g. 1,2")
        p.add_argument("--hot-cache-size", help="hot cache cap (default 8GB)")
        p.add_argument("--ssd-cache-size", help="paged SSD cache cap (default auto 80GB/40GB)")
        p.add_argument("--envelope-reasoning-effort", help="reasoning effort for Track D (default off)")

    p = sub.add_parser("doctor", help="probe hardware + host health")
    p.add_argument("--port", type=int, default=8099)
    p.add_argument("--models-dir", default="models")
    p.add_argument("--model", action="append", help="optional model id or TOML path (repeatable)")
    p.add_argument("--baseline-panics", type=int, default=0)

    p = sub.add_parser("concurrency", help="Track A: subagent concurrency & cache purge")
    p.add_argument("--model", required=True)
    p.add_argument("--reasoning-effort")
    common(p)
    conc_opts(p)

    p = sub.add_parser("context", help="Track B: healthy context envelope")
    p.add_argument("--model", required=True)
    common(p)
    ctx_opts(p)

    p = sub.add_parser("agentic", help="Track C: agentic task suite")
    p.add_argument("--model", required=True)
    p.add_argument("--reasoning-effort")
    common(p)
    agent_opts(p)

    p = sub.add_parser("fidelity", help="Track Q: deterministic exact-match & KL divergence")
    p.add_argument("--model", required=True)
    p.add_argument("--reasoning-effort", default="high")
    common(p)

    p = sub.add_parser("envelope", help="Track D: joint subagent x context operating envelope")
    p.add_argument("--model", required=True)
    common(p)
    env_opts(p)
    p.add_argument("--hard-stop-wired-gb", type=float, default=None)

    p = sub.add_parser("run", help="full serialized pipeline for one or more models")
    p.add_argument("--model", required=True, action="append", help="repeatable")
    p.add_argument("--skip", help="comma list of tracks to skip")
    p.add_argument("--reasoning-effort")
    common(p)
    conc_opts(p)
    ctx_opts(p)
    agent_opts(p)
    env_opts(p)

    p = sub.add_parser("validate", help="cross-arm parity / fairness gate")
    p.add_argument("--results", default="results")
    p.add_argument("--models", help="comma list of model ids (default: all)")

    sub.add_parser("report", help="build Model Cards / leaderboard (args forwarded to m5bench.report)", add_help=False)

    p = sub.add_parser("verify-tasks", help="Oracle=1 & Nop=0 sanity across tasks/")
    p.add_argument("--tasks", default="tasks")
    p.add_argument("--task-ids")
    p.add_argument("--json")
    p.add_argument("-v", "--verbose", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "report":
        return cmd_report(argparse.Namespace(), argv[1:])
    args = build_parser().parse_args(argv)
    handlers = {
        "doctor": cmd_doctor,
        "concurrency": cmd_concurrency,
        "context": cmd_context,
        "fidelity": cmd_fidelity,
        "envelope": cmd_envelope,
        "agentic": cmd_agentic,
        "run": cmd_run,
        "validate": cmd_validate,
        "verify-tasks": cmd_verify_tasks,
    }
    return int(handlers[args.cmd](args) or 0)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
