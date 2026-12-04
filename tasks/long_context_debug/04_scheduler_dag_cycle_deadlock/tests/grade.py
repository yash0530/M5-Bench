"""Grader for long_context_debug/04_scheduler_dag_cycle_deadlock."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _m5grade as g  # noqa: E402

CFG = g.BugfixConfig(protected=("pyproject.toml", "README.md", "docs/", "specs/"))

if __name__ == "__main__":
    g.main(lambda ctx, rep: g.grade_bugfix_reverse(ctx, rep, CFG), reverse_required=True)
