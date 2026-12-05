"""Grader for multi_hop_synthesis/03_feature_flag_eval_precedence."""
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
        "src/prism_flag/models.py",
        "src/prism_flag/telemetry.py",
        "src/prism_flag/validator.py",
        "src/prism_flag/simulator.py",
        "src/prism_flag/audit_diff.py",
        "src/prism_flag/snapshots.py",
        "src/prism_flag/telemetry_exporter.py",
        "tests/test_smoke_bucketing.py",
        "tests/test_smoke_segments.py",
        "tests/test_smoke_overrides.py",
        "tests/test_smoke_evaluator.py",
    )
)

if __name__ == "__main__":
    g.main(lambda ctx, rep: g.grade_bugfix_reverse(ctx, rep, CFG), reverse_required=True)