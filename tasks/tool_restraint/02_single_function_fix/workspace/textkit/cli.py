"""``python3 -m textkit.cli`` — small helpers for ops scripts.

    python3 -m textkit.cli seconds 1h30m      -> 5400.0
    python3 -m textkit.cli format 5400        -> 90m
    python3 -m textkit.cli human 1h30m        -> 1 hour, 30 minutes
    python3 -m textkit.cli slug "Nightly ETL" -> nightly-etl
"""
from __future__ import annotations

import sys
from datetime import timedelta

from .durations import format_duration, humanize, parse_duration
from .slug import slugify


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, arg = argv
    try:
        if cmd == "seconds":
            print(parse_duration(arg).total_seconds())
        elif cmd == "format":
            print(format_duration(timedelta(seconds=float(arg))))
        elif cmd == "human":
            print(humanize(parse_duration(arg)))
        elif cmd == "slug":
            print(slugify(arg))
        else:
            print("unknown command %r" % cmd, file=sys.stderr)
            return 2
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
