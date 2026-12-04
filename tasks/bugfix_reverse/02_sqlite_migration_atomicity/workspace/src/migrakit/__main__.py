"""``python -m migrakit {up,status} DB_PATH MIGRATIONS_DIR``"""
from __future__ import annotations

import argparse
import sys

from .runner import ChecksumMismatch, MigrationError, migrate, status


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="migrakit")
    ap.add_argument("command", choices=["up", "status"])
    ap.add_argument("database")
    ap.add_argument("directory")
    ns = ap.parse_args(argv)
    try:
        if ns.command == "up":
            done = migrate(ns.database, ns.directory)
            sys.stdout.write("".join(f"applied {v}\n" for v in done) or "up to date\n")
        else:
            for version, name, state in status(ns.database, ns.directory):
                sys.stdout.write(f"{version:>5}  {state:<8}  {name}\n")
    except (MigrationError, ChecksumMismatch) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
