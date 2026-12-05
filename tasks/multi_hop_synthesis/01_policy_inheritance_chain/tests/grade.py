"""Grader for multi_hop_synthesis/01_policy_inheritance_chain."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _m5grade as g  # noqa: E402

CFG = g.BugfixConfig(
    protected=(
        "pyproject.toml",
        "README.md",
        "docs/",
        "specs/",
        "src/aegis_iam/models.py",
        "src/aegis_iam/audit_log.py",
        "src/aegis_iam/compiler.py",
        "src/aegis_iam/simulator.py",
        "tests/test_smoke_hierarchy.py",
        "tests/test_smoke_matcher.py",
        "tests/test_smoke_conditions.py",
        "tests/test_smoke_evaluator.py",
        "tests/test_smoke_simulator.py",
    )
)

if __name__ == "__main__":
    g.main(lambda ctx, rep: g.grade_bugfix_reverse(ctx, rep, CFG), reverse_required=True)
