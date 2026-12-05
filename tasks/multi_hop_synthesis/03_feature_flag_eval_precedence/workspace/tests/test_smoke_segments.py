"""Smoke tests for basic segment rules and explicit ID inclusion/exclusion."""
from __future__ import annotations

from pathlib import Path

from prism_flag import FlagEvalRequest, evaluate_segment, load_segments


SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_smoke_segment_rules_and_id_lists():
    segments = load_segments(SPECS_DIR / "segments.json")

    req_vip = FlagEvalRequest("prod", "usr-vip-1", 1_700_000_000)
    assert evaluate_segment("enterprise-tier", req_vip, segments)

    req_suspended = FlagEvalRequest("prod", "usr-suspended-1", 1_700_000_000, attributes={"plan": "enterprise"})
    assert not evaluate_segment("enterprise-tier", req_suspended, segments)

    req_geo = FlagEvalRequest("prod", "usr-100", 1_700_000_000, attributes={"country": "US"})
    assert evaluate_segment("us-eu-regions", req_geo, segments)
