#!/usr/bin/env bash
# Oracle: replace the awk/jq rollup (which mis-parses the v2 column skew, ignores
# .gz/rotated inputs, mangles BOM/CRLF/invalid-UTF-8 lines, rounds latencies
# through floats, and mis-orders percentiles/top IPs) with a stdlib Python
# implementation of docs/LOG_FORMAT.md, keeping the run.sh CLI contract.
set -euo pipefail
cat > pipeline/summarize.py <<'PYEOF'
#!/usr/bin/env python3
"""Reference access-log rollup implementing docs/LOG_FORMAT.md exactly.

Usage: summarize.py LOG_DIR OUT_DIR   (writes OUT_DIR/summary.json)
"""
from __future__ import annotations

import gzip
import json
import os
import re
import sys
from decimal import ROUND_HALF_UP, Decimal

NAME_RE = re.compile(r"^access[^/]*\.log(\.[0-9]+)?(\.gz)?$")
TS_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?Z$")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
SPLIT_RE = re.compile(r"[ \t]+")
BOM = b"\xef\xbb\xbf"


def normalize_path(path: str) -> str:
    for sep in ("?", "#"):
        idx = path.find(sep)
        if idx != -1:
            path = path[:idx]
    segs = []
    for seg in path.split("/"):
        if seg and seg.isascii() and seg.isdigit():
            segs.append(":id")
        elif UUID_RE.match(seg):
            segs.append(":uuid")
        else:
            segs.append(seg)
    out = "/".join(segs)
    if len(out) > 1 and out.endswith("/"):
        out = out[:-1]
    return out or "/"


def latency_ms(raw: str, version: int):
    if version == 1:
        if not re.fullmatch(r"[0-9]+", raw):
            return None
        return int(raw)
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)?", raw):
        return None
    return int((Decimal(raw) * 1000).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def parse_line(text: str):
    fields = SPLIT_RE.split(text.strip(" \t"))
    if len(fields) == 7:
        ts, ip, method, path, status, nbytes, lat = fields
        version = 1
    elif len(fields) == 8:
        ts, _host, ip, method, path, status, nbytes, lat = fields
        version = 2
    else:
        return None
    if not TS_RE.match(ts):
        return None
    if method not in METHODS:
        return None
    if not path.startswith("/"):
        return None
    if not re.fullmatch(r"[1-5][0-9][0-9]", status):
        return None
    if not (nbytes == "-" or re.fullmatch(r"[0-9]+", nbytes)):
        return None
    ms = latency_ms(lat, version)
    if ms is None:
        return None
    return ip, method + " " + normalize_path(path), int(status), ms


def iter_lines(path: str):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rb") as fh:
        data = fh.read()
    if data.startswith(BOM):
        data = data[len(BOM):]
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    for raw in lines:
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        yield raw


def nearest_rank(sorted_vals, pct: int) -> int:
    n = len(sorted_vals)
    k = (pct * n + 99) // 100
    return sorted_vals[max(k, 1) - 1]


def summarize(log_dir: str) -> dict:
    files = sorted(
        f for f in os.listdir(log_dir)
        if NAME_RE.match(f) and os.path.isfile(os.path.join(log_dir, f))
    )
    malformed = 0
    endpoints = {}
    ips = {}
    classes = {"1xx": 0, "2xx": 0, "3xx": 0, "4xx": 0, "5xx": 0}
    total = 0
    for name in files:
        for raw in iter_lines(os.path.join(log_dir, name)):
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                malformed += 1
                continue
            stripped = text.strip(" \t")
            if not stripped or stripped.startswith("#"):
                continue
            rec = parse_line(text)
            if rec is None:
                malformed += 1
                continue
            ip, key, status, ms = rec
            total += 1
            ips[ip] = ips.get(ip, 0) + 1
            classes["%dxx" % (status // 100)] += 1
            ep = endpoints.setdefault(key, {"lat": [], "errors": 0})
            ep["lat"].append(ms)
            if status >= 500:
                ep["errors"] += 1
    out_eps = {}
    for key in sorted(endpoints):
        lat = sorted(endpoints[key]["lat"])
        n = len(lat)
        errs = endpoints[key]["errors"]
        out_eps[key] = {
            "count": n,
            "errors": errs,
            "error_rate": round(errs / n, 4),
            "p50_ms": nearest_rank(lat, 50),
            "p95_ms": nearest_rank(lat, 95),
        }
    top = sorted(ips.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    return {
        "files": files,
        "total_requests": total,
        "malformed_lines": malformed,
        "status_classes": classes,
        "endpoints": out_eps,
        "top_ips": [{"ip": ip, "count": c} for ip, c in top],
    }


def main(argv) -> int:
    log_dir = argv[1] if len(argv) > 1 else "logs"
    out_dir = argv[2] if len(argv) > 2 else "out"
    os.makedirs(out_dir, exist_ok=True)
    summary = summarize(log_dir)
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, sort_keys=False)
        fh.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
PYEOF

cat > pipeline/run.sh <<'SHEOF'
#!/usr/bin/env bash
# Nightly access-log rollup.
#   usage: pipeline/run.sh [LOG_DIR] [OUT_DIR]
# Writes OUT_DIR/summary.json (contract: docs/LOG_FORMAT.md).
set -euo pipefail
LOG_DIR="${1:-logs}"
OUT_DIR="${2:-out}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$(command -v python3.12 || command -v python3)"
"$PY" "$HERE/summarize.py" "$LOG_DIR" "$OUT_DIR"
echo "wrote $OUT_DIR/summary.json"
SHEOF
chmod +x pipeline/run.sh pipeline/summarize.py
rm -f pipeline/aggregate.awk pipeline/endpoint_stats.awk
bash pipeline/run.sh logs out
