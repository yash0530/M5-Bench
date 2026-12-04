#!/usr/bin/env python3
"""Deterministic generator for messy access-log fixtures.

Usage: gen_logs.py OUT_DIR SEED [SCALE]

Produces a log directory exhibiting every quirk documented in LOG_FORMAT.md:
gzip rotations, CRLF + BOM files, v1/v2 column skew, sub-ms half-up latencies,
invalid UTF-8, decoy files, ties at the top-IP cut-off, truncated final lines.
"""
from __future__ import annotations

import gzip
import os
import random
import sys
import uuid

PATHS = [
    "/api/users",
    "/api/users/{id}",
    "/api/users/{id}/orders",
    "/api/orders/{uuid}",
    "/api/orders/{uuid}/items/{id}",
    "/api/v2/search?q={word}",
    "/api/v2/items/{id}/",
    "/healthz",
    "/",
    "/static/app.{id}.js",
    "/api/v2/reports/2026/summary",
]
WORDS = ["shoes", "red+hat", "caf%C3%A9", "x", "a/b", "laptop"]
METHODS = ["GET"] * 8 + ["POST", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
STATUSES = [200] * 30 + [201, 204, 301, 304, 304, 400, 401, 404, 404, 429, 500, 502, 503, 101]
HOSTS = ["web-1", "web-2", "web-3", "edge-ams", "edge-sfo"]


def fill_path(rng: random.Random) -> str:
    p = rng.choice(PATHS)
    while "{id}" in p:
        p = p.replace("{id}", str(rng.randint(1, 99999)), 1)
    while "{uuid}" in p:
        p = p.replace("{uuid}", str(uuid.UUID(int=rng.getrandbits(128))), 1)
    if "{word}" in p:
        p = p.replace("{word}", rng.choice(WORDS))
    if rng.random() < 0.04 and "?" not in p:
        p += "?utm_source=mail&ref=" + str(rng.randint(1, 9))
    if rng.random() < 0.02:
        p += "#frag"
    return p


def ts(rng: random.Random, day: int) -> str:
    base = "2026-11-%02dT%02d:%02d:%02d" % (day, rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59))
    if rng.random() < 0.2:
        base += ".%03d" % rng.randint(0, 999)
    return base + "Z"


def lat_v1(rng: random.Random) -> str:
    return str(int(rng.expovariate(1 / 120.0)))


def lat_v2(rng: random.Random) -> str:
    r = rng.random()
    if r < 0.08:
        # exact half-millisecond values: half-up rounding matters
        return "0.%03d5" % rng.randint(0, 120)
    if r < 0.11:
        return str(rng.randint(1, 3))
    return "%.3f" % (rng.expovariate(1 / 0.120))


def ip_plan(rng: random.Random, n_valid: int):
    """Fixed heavy hitters (with ties straddling the top-5 cut) + long tail."""
    heavy = [
        ("10.0.0.9", 61),
        ("10.0.0.10", 61),
        ("192.168.1.20", 74),
        ("10.0.0.100", 52),
        ("10.0.0.11", 52),
        ("172.16.4.2", 52),
        ("10.0.0.2", 49),
    ]
    scale = n_valid / 2500.0
    ips = []
    for ip, c in heavy:
        ips.extend([ip] * max(2, int(c * scale)))
    while len(ips) < n_valid:
        ips.append("172.20.%d.%d" % (rng.randint(0, 40), rng.randint(1, 254)))
    ips = ips[:n_valid]
    rng.shuffle(ips)
    return ips


def make_valid(rng: random.Random, ip: str, version: int, day: int) -> str:
    method = rng.choice(METHODS)
    path = fill_path(rng)
    status = rng.choice(STATUSES)
    nbytes = "-" if rng.random() < 0.05 else str(rng.randint(0, 90000))
    sep = "\t" if rng.random() < 0.03 else (" " if rng.random() < 0.95 else "  ")
    if version == 1:
        fields = [ts(rng, day), ip, method, path, str(status), nbytes, lat_v1(rng)]
    else:
        fields = [ts(rng, day), rng.choice(HOSTS), ip, method, path, str(status), nbytes, lat_v2(rng)]
    return sep.join(fields)


def make_malformed(rng: random.Random, version: int, day: int) -> bytes:
    ip = "198.51.100.%d" % rng.randint(1, 254)
    kind = rng.randint(0, 8)
    t = ts(rng, day)
    if kind == 0:
        line = "%s %s GET /api/users - 512 12" % (t, ip)  # status '-'
    elif kind == 1:
        line = "%s %s GET /api/users 200 512 12" % (t[:-1], ip)  # no Z
    elif kind == 2:
        line = "%s %s GET /api/users 200 512" % (t, ip)  # 6 fields
    elif kind == 3:
        line = "%s web-1 %s GET /api/users 200 512 0.012 extra" % (t, ip)  # 9 fields
    elif kind == 4:
        line = "%s %s OPTIONS * 200 0 1" % (t, ip)  # path not absolute
    elif kind == 5:
        line = "%s %s PRI /api/users 200 0 1" % (t, ip)  # bogus method
    elif kind == 6:
        line = "%s web-2 %s GET /api/users 200 512 12ms" % (t, ip)  # bad latency
    elif kind == 7:
        line = "%s %s GET /api/users 2000 512 12" % (t, ip)  # status out of range
    else:
        return ("%s edge-ams %s GET /caf" % (t, ip)).encode() + b"\xe9/menu 200 77 0.004"  # latin-1
    if version == 2 and kind in (0, 1, 2, 4, 5, 7):
        parts = line.split(" ")
        parts.insert(1, "web-3")
        if kind in (0, 1, 4, 5, 7):
            parts[-1] = "0.012"
        line = " ".join(parts)
    return line.encode()


def build(out_dir: str, seed: int, scale: float = 1.0) -> None:
    rng = random.Random(seed)
    os.makedirs(out_dir, exist_ok=True)
    # name, versions, day, n_valid, n_malformed, crlf, bom, gz, header, truncated tail
    specs = [
        ("access.log", "2", 28, 520, 9, False, True, False, True, False),
        ("access.log.1", "12", 27, 480, 7, True, False, False, False, False),
        ("access.log.2.gz", "1", 26, 470, 6, False, False, True, True, False),
        ("access.log.3.gz", "1", 25, 400, 5, False, False, True, False, True),
        ("access-edge.log", "2", 28, 380, 11, False, False, False, False, False),
        ("access-edge.log.1.gz", "2", 27, 250, 4, False, False, True, False, False),
    ]
    n_valid_total = sum(max(20, int(s[3] * scale)) for s in specs)
    ips = ip_plan(rng, n_valid_total)
    cursor = 0
    for name, versions, day, n_valid, n_bad, crlf, bom, gz, header, trunc in specs:
        n_valid = max(20, int(n_valid * scale))
        n_bad = max(2, int(n_bad * min(1.0, scale * 2)))
        rows = []
        for i in range(n_valid):
            v = 2 if versions == "2" else 1 if versions == "1" else (1 if i < n_valid // 2 else 2)
            rows.append(make_valid(rng, ips[cursor], v, day).encode())
            cursor += 1
        for _ in range(n_bad):
            v = 2 if "2" in versions else 1
            rows.insert(rng.randint(0, len(rows)), make_malformed(rng, v, day))
        if name == "access-edge.log":
            for _ in range(4):
                bad = b"%s edge-sfo 203.0.113.7 GET /men\xfc 200 5 0.001" % ts(rng, day).encode()
                rows.insert(rng.randint(0, len(rows)), bad)
        for _ in range(3):
            rows.insert(rng.randint(0, len(rows)), b"")
        if crlf:
            rows.insert(rng.randint(0, len(rows)), b"   ")
        if header:
            hdr = b"# fields: ts ip method path status bytes latency_ms" if versions == "1" else b"# fields: ts host ip method path status bytes latency_s"
            rows.insert(0, hdr)
        eol = b"\r\n" if crlf else b"\n"
        data = eol.join(rows) + eol
        if trunc:
            data += b"2026-11-25T23:59:59Z 10.9.9.9 GET /api/us"
        if bom:
            data = b"\xef\xbb\xbf" + data
        path = os.path.join(out_dir, name)
        if gz:
            with open(path, "wb") as fh:
                with gzip.GzipFile(filename="", mode="wb", fileobj=fh, mtime=0) as gzfh:
                    gzfh.write(data)
        else:
            with open(path, "wb") as fh:
                fh.write(data)
    # decoys that must be ignored
    with open(os.path.join(out_dir, "access.log.old"), "wb") as fh:
        fh.write(b"2026-10-01T00:00:00Z 10.0.0.2 GET /api/users 200 1 1\n" * 50)
    with open(os.path.join(out_dir, "error.log"), "wb") as fh:
        fh.write(b"2026-11-28T01:02:03Z [error] upstream timed out (110) while reading response header\n" * 20)


if __name__ == "__main__":
    build(sys.argv[1], int(sys.argv[2]), float(sys.argv[3]) if len(sys.argv) > 3 else 1.0)
