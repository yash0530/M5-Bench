#!/usr/bin/env python3
"""Validate every services/*/deploy.json (CI gate). Exit 1 on any violation."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
REQUIRED = ["service", "team", "image", "replicas", "resources", "ports", "allowedCallers", "env", "healthcheck"]


def validate(path: Path, known: set[str]) -> list[str]:
    errs = []
    try:
        doc = json.loads(path.read_text())
    except ValueError as exc:
        return ["%s: invalid JSON: %s" % (path, exc)]
    for k in REQUIRED:
        if k not in doc:
            errs.append("%s: missing key %s" % (path, k))
    if errs:
        return errs
    if doc["service"] != path.parent.name:
        errs.append("%s: service name %r does not match directory" % (path, doc["service"]))
    if not SEMVER.match(str(doc["image"].get("tag", ""))):
        errs.append("%s: image.tag must be semver" % path)
    if not isinstance(doc["replicas"], int) or not 1 <= doc["replicas"] <= 20:
        errs.append("%s: replicas must be an int in [1, 20]" % path)
    for k, v in doc["env"].items():
        if not re.match(r"^[A-Z][A-Z0-9_]*$", k):
            errs.append("%s: bad env name %s" % (path, k))
        if not isinstance(v, str):
            errs.append("%s: env %s must be a string" % (path, k))
    callers = doc["allowedCallers"]
    if len(set(callers)) != len(callers):
        errs.append("%s: duplicate allowedCallers" % path)
    for c in callers:
        if c not in known:
            errs.append("%s: unknown caller %s" % (path, c))
    return errs


def main() -> int:
    files = sorted((ROOT / "services").glob("*/deploy.json"))
    known = {f.parent.name for f in files}
    errs = []
    for f in files:
        errs.extend(validate(f, known))
    for e in errs:
        print(e, file=sys.stderr)
    print("validated %d manifests, %d error(s)" % (len(files), len(errs)))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
