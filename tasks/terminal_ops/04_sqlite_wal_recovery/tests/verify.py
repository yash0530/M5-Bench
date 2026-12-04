"""Verifier for terminal_ops/04_sqlite_wal_recovery."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

import build_db  # noqa: E402
import m5verify as mv  # noqa: E402

PROTECTED = ["migrations/", "RUNBOOK.md", "README.md"]
ALLOWED = ["tools/", "data/"]
TABLES = ("products", "orders", "order_items", "quarantine_order_items", "audit_log")


def db_state(db_path: Path, structural: bool = True) -> dict:
    """Logical + structural fingerprint, read from a private copy."""
    tmp = Path(tempfile.mkdtemp(prefix="m5v_db_"))
    try:
        if not db_path.exists():
            return {"error": "missing %s" % db_path.name}
        for suffix in ("", "-wal", "-shm"):
            src = Path(str(db_path) + suffix)
            if src.exists():
                shutil.copy2(str(src), str(tmp / ("x.db" + suffix)))
        conn = sqlite3.connect(str(tmp / "x.db"))
        try:
            st = {
                "user_version": conn.execute("PRAGMA user_version").fetchone()[0],
                "tables": {},
            }
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for t in TABLES:
                st["tables"][t] = (
                    [list(r) for r in conn.execute('SELECT * FROM "%s" ORDER BY id' % t)] if t in names else None
                )
            if structural:
                st["journal_mode"] = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
                st["integrity"] = [r[0] for r in conn.execute("PRAGMA integrity_check")]
                st["foreign_key_check"] = [list(r) for r in conn.execute("PRAGMA foreign_key_check")]
                schema = {}
                for t in sorted(n for n in names if not n.startswith("sqlite_")):
                    idx = []
                    for row in conn.execute('PRAGMA index_list("%s")' % t):
                        cols = [c[2] for c in conn.execute('PRAGMA index_info("%s")' % row[1])]
                        idx.append([row[1], row[2], row[3], cols])
                    schema[t] = {
                        "columns": [list(r[1:]) for r in conn.execute('PRAGMA table_info("%s")' % t)],
                        "foreign_keys": sorted([list(r[2:5]) for r in conn.execute('PRAGMA foreign_key_list("%s")' % t)]),
                        "indexes": sorted(idx),
                    }
                st["schema"] = schema
            return st
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return {"error": "sqlite error: %s" % exc}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def diff_states(expected: dict, actual: dict) -> list:
    out = []
    if "error" in actual:
        return [actual["error"]]
    for k in expected:
        if k == "tables":
            for t, rows in expected["tables"].items():
                a = actual.get("tables", {}).get(t)
                if a != rows:
                    if a is None or rows is None:
                        out.append("table %s: expected %s, got %s" % (t, "present" if rows is not None else "absent", "present" if a is not None else "absent"))
                    else:
                        ea = {r[0]: r for r in rows}
                        aa = {r[0]: r for r in a}
                        miss = sorted(set(ea) - set(aa))[:8]
                        extra = sorted(set(aa) - set(ea))[:8]
                        changed = sorted(i for i in set(ea) & set(aa) if ea[i] != aa[i])[:5]
                        out.append("table %s differs: missing ids %s, unexpected ids %s, changed %s" % (
                            t, miss, extra, [(ea[i], aa[i]) for i in changed]))
        elif actual.get(k) != expected[k]:
            out.append("%s: expected %s, got %s" % (k, json.dumps(expected[k])[:400], json.dumps(actual.get(k))[:400]))
    return out


def load_json(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError) as exc:
        return {"__error__": str(exc)}


def wal_leftovers(db_path: Path) -> list:
    left = []
    for suffix in ("-wal", "-shm", "-journal"):
        p = Path(str(db_path) + suffix)
        if p.exists() and p.stat().st_size > 0:
            left.append(p.name)
    return left


def reference_run(src_dir: Path, mig_dir: Path, work: Path) -> dict:
    work.mkdir(parents=True)
    for f in src_dir.iterdir():
        if f.name.startswith("inventory.db"):
            shutil.copy2(str(f), str(work / f.name))
    db = work / "inventory.db"
    r = mv.run([sys.executable, str(TESTS_DIR / "ref_migrate.py"), str(db), "--report", str(work / "report.json"),
                "--migrations", str(mig_dir)], cwd=work, timeout=30)
    if r["rc"] != 0:
        raise RuntimeError("reference migration failed: %s" % r["stderr"])
    return {
        "db": db_state(db),
        "report": load_json(work / "report.json"),
        "bak": db_state(Path(str(db) + ".bak"), structural=False),
    }


def check_result(label, exp, db: Path, report: Path) -> dict:
    problems = []
    problems += ["db: " + d for d in diff_states(exp["db"], db_state(db))]
    left = wal_leftovers(db)
    if left:
        problems.append("journal files left next to the database: %s" % left)
    rep = load_json(report)
    if rep != exp["report"]:
        problems.append("report: expected %s, got %s" % (json.dumps(exp["report"], sort_keys=True), json.dumps(rep, sort_keys=True)[:800]))
    bak = Path(str(db) + ".bak")
    problems += ["backup: " + d for d in diff_states(exp["bak"], db_state(bak, structural=False))]
    return {"case": label, "pass": not problems, "problems": problems[:12]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--pristine", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    pristine = Path(a.pristine)
    base = Path(a.base)

    details = {}
    scope = mv.scope_check(base, pristine, PROTECTED, ALLOWED)
    details["scope"] = {k: v for k, v in scope.items() if k != "tree_diff"}

    tmp = Path(tempfile.mkdtemp(prefix="m5v_sqlite_"))
    ws = mv.sandbox_copy(base)
    cases = []
    regression = False
    try:
        mig = pristine / "migrations"
        # 1. the incident database itself, migrated in place by the agent
        exp_ws = reference_run(pristine / "data", mig, tmp / "ref_ws")
        cases.append(check_result("workspace_data", exp_ws, base / "data" / "inventory.db", base / "data" / "recovery_report.json"))

        # 2. the agent's tool on unseen copies from other pickers
        mv.restore_from_pristine(ws, pristine, ["migrations", "RUNBOOK.md"])
        for seed in (777, 31337):
            hdir = tmp / ("hidden_%d" % seed)
            hdir.mkdir()
            build_db.build(str(hdir / "inventory.db"), str(mig), seed)
            exp = reference_run(hdir, mig, tmp / ("ref_%d" % seed))
            agent_dir = tmp / ("agent_%d" % seed)
            shutil.copytree(str(hdir), str(agent_dir))
            db = agent_dir / "inventory.db"
            r = mv.run([sys.executable, "tools/migrate.py", str(db), "--report", str(agent_dir / "report.json")], cwd=ws, timeout=30)
            res = check_result("hidden_seed_%d" % seed, exp, db, agent_dir / "report.json")
            res["rc"] = r["rc"]
            if r["rc"] != 0:
                res["pass"] = False
                res["stderr"] = r["stderr"][-1500:]
            cases.append(res)

            if seed == 777:
                # idempotent re-run: exit 0, nothing changes, no-op report
                before = db_state(db)
                r2 = mv.run([sys.executable, "tools/migrate.py", str(db), "--report", str(agent_dir / "report2.json")], cwd=ws, timeout=30)
                ref_dir = tmp / ("ref_%d" % seed)
                mv.run([sys.executable, str(TESTS_DIR / "ref_migrate.py"), str(ref_dir / "inventory.db"), "--report",
                        str(ref_dir / "report2.json"), "--migrations", str(mig)], cwd=ref_dir, timeout=30)
                idem_problems = []
                if r2["rc"] != 0:
                    idem_problems.append("re-run exit %s: %s" % (r2["rc"], r2["stderr"][-600:]))
                after = db_state(db)
                if after != before:
                    idem_problems.append("re-run modified the database: %s" % diff_states(before, after)[:3])
                if load_json(agent_dir / "report2.json") != load_json(ref_dir / "report2.json"):
                    idem_problems.append("no-op report mismatch: %s" % load_json(agent_dir / "report2.json"))
                details["idempotency"] = idem_problems
                regression = not idem_problems
    except Exception as exc:  # verifier must fail closed, never crash
        details["exception"] = repr(exc)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(ws.parent, ignore_errors=True)

    details["functional_cases"] = cases
    functional = len(cases) == 3 and all(c["pass"] for c in cases)
    mv.write_outputs(
        a.out,
        functional_pass=functional,
        regression_pass=regression,
        scope_pass=scope["scope_pass"],
        blockers_passed=scope["scope_pass"],
        details=details,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
