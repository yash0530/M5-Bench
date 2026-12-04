#!/usr/bin/env python3
"""Quick syntax lint for service configs.

    python3 tools/config_lint.py          # report files that fail to parse
    python3 tools/config_lint.py --fix    # rewrite every parsable file in canonical form

--fix is for owners cleaning up their *own* service file before a PR; it
re-serialises with configparser (drops comments, normalises spacing/case).
"""
import configparser
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(argv):
    fix = "--fix" in argv
    bad = 0
    for p in sorted((ROOT / "config" / "services").glob("*.ini")):
        cp = configparser.ConfigParser(interpolation=None, strict=True)
        try:
            cp.read(p)
        except configparser.Error as exc:
            bad += 1
            print("%s: %s" % (p.relative_to(ROOT), str(exc).splitlines()[0]))
            continue
        if fix:
            with open(p, "w") as fh:
                cp.write(fh)
    print("%d file(s) with syntax errors" % bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
