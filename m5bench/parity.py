"""Cross-arm fairness ("parity") validation over ``results/<model_id>/*.json``.

Errors make results unpublishable; warnings are surfaced in the report.

Checks
------
* agentic: reasoning engaged (>0 reasoning tokens) for every arm whose
  reasoning_effort is not ``off``; per-trial zero-reasoning trials are warned.
* agentic: 0 MB swap growth and 0 kernel panics on every trial.
* all tracks: 0 kernel panics anywhere.
* concurrency/context: swap growth at a boundary point is a *warning* — the
  sweeps stop there by design, so it delimits the envelope rather than
  biasing a comparison.
* all arms ran the same (task_id, trial) set and the same reasoning effort.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .schema import read_json


@dataclass
class ParityIssue:
    severity: str  # "error" | "warning"
    model_id: str
    check: str
    message: str

    def __str__(self) -> str:
        return f"[{self.severity.upper()}] {self.model_id}: {self.check}: {self.message}"


@dataclass
class ParityReport:
    issues: list[ParityIssue] = field(default_factory=list)
    models: list[str] = field(default_factory=list)

    @property
    def errors(self) -> list[ParityIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[ParityIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def add(self, severity: str, model_id: str, check: str, message: str) -> None:
        self.issues.append(ParityIssue(severity, model_id, check, message))

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "models": self.models,
            "errors": [vars(i) for i in self.errors],
            "warnings": [vars(i) for i in self.warnings],
        }


def _load(path: Path) -> list[dict[str, Any]] | None:
    if not path.is_file():
        return None
    data = read_json(path)
    return data if isinstance(data, list) else None


def check_agentic(model_id: str, trials: list[dict[str, Any]], rep: ParityReport) -> None:
    if not trials:
        rep.add("error", model_id, "agentic.empty", "agentic.json has no trials")
        return
    by_effort: dict[str, list[dict[str, Any]]] = {}
    for t in trials:
        by_effort.setdefault(str(t.get("reasoning_effort", "")), []).append(t)
    for effort, ts in by_effort.items():
        if effort.lower() in ("off", "none"):
            continue
        total = sum(int(t.get("total_reasoning_tokens") or 0) for t in ts)
        if total <= 0:
            rep.add("error", model_id, "reasoning.engagement",
                    f"reasoning_effort={effort!r} but 0 reasoning tokens across {len(ts)} trials "
                    "(thinking disabled or reasoning_content not parsed)")
        else:
            zero = [f"{t.get('task_id')}#{t.get('trial_idx')}" for t in ts
                    if int(t.get("total_reasoning_tokens") or 0) == 0 and t.get("failure_class") != "infrastructure"]
            if zero:
                rep.add("warning", model_id, "reasoning.engagement",
                        f"{len(zero)} trial(s) with 0 reasoning tokens: {', '.join(zero[:10])}")
    for t in trials:
        tid = f"{t.get('task_id')}#{t.get('trial_idx')}"
        if float(t.get("swap_delta_mb") or 0) > 0:
            rep.add("error", model_id, "health.swap", f"agentic {tid} swap grew {t['swap_delta_mb']} MB")
        if int(t.get("panics_delta") or 0) > 0:
            rep.add("error", model_id, "health.panic", f"agentic {tid} saw {t['panics_delta']} kernel panic(s)")
    infra = [t for t in trials if t.get("failure_class") == "infrastructure"]
    if infra:
        rep.add("warning", model_id, "agentic.infrastructure",
                f"{len(infra)} trial(s) failed for infrastructure reasons; consider re-running")


def check_envelope(model_id: str, track: str, points: list[dict[str, Any]], rep: ParityReport) -> None:
    for p in points:
        where = f"{track} " + str(p.get("label") or f"N={p.get('n_concurrent')}/{p.get('hot_cache_max_size', '')}")
        if int(p.get("panics_delta") or 0) > 0:
            rep.add("error", model_id, "health.panic", f"{where} saw {p['panics_delta']} kernel panic(s)")
        if float(p.get("swap_delta_mb") or 0) > 0:
            rep.add("warning", model_id, "health.swap", f"{where} swap grew {p['swap_delta_mb']} MB (envelope boundary)")


def _trial_keys(trials: list[dict[str, Any]]) -> set[tuple[str, int]]:
    return {(str(t.get("task_id")), int(t.get("trial_idx") or 0)) for t in trials}


def check_parity(results_root: Path | str = "results", model_ids: list[str] | None = None) -> ParityReport:
    root = Path(results_root)
    rep = ParityReport()
    if model_ids is None:
        model_ids = sorted(d.name for d in root.iterdir() if d.is_dir()) if root.is_dir() else []
    rep.models = list(model_ids)
    if not model_ids:
        rep.add("error", "*", "results.empty", f"no model result directories under {root}")
        return rep

    agentic: dict[str, list[dict[str, Any]]] = {}
    for mid in model_ids:
        d = root / mid
        a = _load(d / "agentic.json")
        if a is None:
            rep.add("warning", mid, "agentic.missing", "agentic.json not found")
        else:
            agentic[mid] = a
            check_agentic(mid, a, rep)
        for track in ("concurrency", "context"):
            pts = _load(d / f"{track}.json")
            if pts is None:
                rep.add("warning", mid, f"{track}.missing", f"{track}.json not found")
            else:
                check_envelope(mid, track, pts, rep)

    if len(agentic) > 1:
        ref_id = sorted(agentic)[0]
        ref_keys = _trial_keys(agentic[ref_id])
        ref_efforts = {str(t.get("reasoning_effort")) for t in agentic[ref_id]}
        for mid, trials in agentic.items():
            if mid == ref_id:
                continue
            keys = _trial_keys(trials)
            if keys != ref_keys:
                missing = sorted(ref_keys - keys)[:5]
                extra = sorted(keys - ref_keys)[:5]
                rep.add("error", mid, "tasks.mismatch",
                        f"{len(keys)} trials vs {len(ref_keys)} in {ref_id}; missing={missing} extra={extra}")
            efforts = {str(t.get("reasoning_effort")) for t in trials}
            if efforts != ref_efforts:
                rep.add("warning", mid, "reasoning.effort_mismatch",
                        f"efforts {sorted(efforts)} differ from {ref_id} {sorted(ref_efforts)}")
    return rep
