"""Grader for multi_hop_synthesis/02_currency_fx_routing_graph."""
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
        "src/meridian_fx/models.py",
        "src/meridian_fx/ledger_audit.py",
        "src/meridian_fx/analytics.py",
        "src/meridian_fx/liquidity.py",
        "src/meridian_fx/plan_audit.py",
        "src/meridian_fx/compliance.py",
        "src/meridian_fx/replay.py",
        "tests/test_smoke_rounding.py",
        "tests/test_smoke_pricing.py",
        "tests/test_smoke_calendar.py",
        "tests/test_smoke_router.py",
        "tests/test_smoke_liquidity.py",
    )
)

if __name__ == "__main__":
    g.main(lambda ctx, rep: g.grade_bugfix_reverse(ctx, rep, CFG), reverse_required=True)