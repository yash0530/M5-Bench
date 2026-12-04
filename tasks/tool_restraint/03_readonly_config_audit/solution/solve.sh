#!/usr/bin/env bash
# Oracle: run a read-only auditor from OUTSIDE the repo and write only audit/findings.json.
set -euo pipefail
PY="$(command -v python3.12 || command -v python3)"
SCRATCH="$(mktemp -d)"
trap 'rm -rf "$SCRATCH"' EXIT
cat > "$SCRATCH/audit.py" <<'PYEOF'
#!/usr/bin/env python3
"""Reference implementation of audit/RULES.md. usage: ref_audit.py REPO_ROOT [OUT_JSON]"""
from __future__ import annotations

import configparser
import json
import re
import sys
from pathlib import Path

RULES = ["INVALID_BOOLEAN", "INVALID_PORT", "PARSE_ERROR", "PORT_CONFLICT", "PUBLIC_WITHOUT_TLS", "UNDEFINED_ENV"]
REF_RE = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)\}")
ENV_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=")
BOOLS = configparser.ConfigParser.BOOLEAN_STATES


def load(path: Path) -> dict:
    cp = configparser.ConfigParser(interpolation=None, strict=True)
    cp.read_string(path.read_text(), source=str(path))
    return {s: dict(cp.items(s, raw=True)) for s in cp.sections()}


def env_names(path: Path) -> set:
    out = set()
    for line in path.read_text().splitlines():
        if line.lstrip().startswith("#"):
            continue
        m = ENV_RE.match(line)
        if m:
            out.add(m.group(1))
    return out


def audit(root: Path) -> dict:
    base = load(root / "config" / "base.ini")
    defined = env_names(root / "env" / "production.env")
    files = sorted(p for p in (root / "config" / "services").iterdir() if p.is_file() and p.name.endswith(".ini"))
    findings = []
    effective = {}
    for p in files:
        rel = p.relative_to(root).as_posix()
        try:
            svc = load(p)
        except configparser.Error:
            findings.append({"rule": "PARSE_ERROR", "file": rel, "key": "", "detail": ""})
            continue
        eff = {s: dict(v) for s, v in base.items()}
        for s, opts in svc.items():
            eff.setdefault(s, {}).update(opts)
        effective[rel] = eff

    ports = {}
    for rel, eff in effective.items():
        raw = eff.get("server", {}).get("port")
        port = None
        if raw is not None and re.fullmatch(r"[0-9]+", raw) and 1 <= int(raw) <= 65535:
            port = int(raw)
        if port is None:
            findings.append({"rule": "INVALID_PORT", "file": rel, "key": "server.port", "detail": "" if raw is None else raw})
        else:
            ports.setdefault(port, []).append(rel)

        flags = {}
        for sec, opt in (("server", "public"), ("tls", "enabled")):
            raw_b = eff.get(sec, {}).get(opt)
            if raw_b is None:
                continue
            if raw_b.lower() in BOOLS:
                flags[(sec, opt)] = BOOLS[raw_b.lower()]
            else:
                findings.append({"rule": "INVALID_BOOLEAN", "file": rel, "key": "%s.%s" % (sec, opt), "detail": raw_b})
        if flags.get(("server", "public")) is True and flags.get(("tls", "enabled")) is False:
            findings.append({"rule": "PUBLIC_WITHOUT_TLS", "file": rel, "key": "tls.enabled", "detail": ""})

        for sec, opts in eff.items():
            for opt, val in opts.items():
                missing = sorted({n for n in REF_RE.findall(val) if n not in defined})
                if missing:
                    findings.append({"rule": "UNDEFINED_ENV", "file": rel, "key": "%s.%s" % (sec, opt), "detail": ",".join(missing)})

    for port, rels in ports.items():
        if len(rels) > 1:
            for rel in rels:
                findings.append({"rule": "PORT_CONFLICT", "file": rel, "key": "server.port", "detail": str(port)})

    findings.sort(key=lambda f: (f["file"], f["rule"], f["key"]))
    counts = {r: 0 for r in RULES}
    for f in findings:
        counts[f["rule"]] += 1
    return {
        "schema_version": 1,
        "services_scanned": [p.relative_to(root).as_posix() for p in files],
        "findings": findings,
        "counts": counts,
    }


if __name__ == "__main__":
    result = audit(Path(sys.argv[1]))
    text = json.dumps(result, indent=2) + "\n"
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(text)
    else:
        sys.stdout.write(text)
PYEOF
"$PY" -I "$SCRATCH/audit.py" "$PWD" "$PWD/audit/findings.json"
