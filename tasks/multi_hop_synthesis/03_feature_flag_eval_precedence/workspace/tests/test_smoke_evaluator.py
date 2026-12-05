"""Smoke tests for happy-path flag catalog loading, validation, and simulation."""
from __future__ import annotations

from pathlib import Path

from prism_flag import FlagEvalRequest, build_exposure_event, evaluate_flag, load_catalog
from prism_flag.audit_diff import detect_cross_env_sticky_leakage, diff_flag_evaluations
from prism_flag.simulator import simulate_cohort
from prism_flag.snapshots import export_catalog_summary
from prism_flag.telemetry_exporter import compute_uniformity_chi_square, format_exposure_ndjson
from prism_flag.validator import validate_catalog


SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_smoke_catalog_validation_and_prereq_happy_path():
    catalog = load_catalog(SPECS_DIR)
    issues = validate_catalog(catalog)
    assert not [i for i in issues if i.severity == "ERROR"]
    snap = export_catalog_summary(catalog)
    assert snap.flag_count == 7 and snap.error_count == 0

    req_enabled = FlagEvalRequest(
        environment="prod",
        entity_id="usr-grpc-pilot",
        timestamp_utc=1_700_000_000,
        attributes={"country": "US", "plan": "enterprise", "app_version": "2.12.0"},
    )
    dec = evaluate_flag("flag_checkout_v3", req_enabled, catalog)
    assert dec.variation_key in ("legacy", "v3_a", "v3_b")
    assert dec.reason == "fallthrough_rollout"

    evt = build_exposure_event(req_enabled, dec)
    assert evt.evaluation_digest == dec.digest

    cohort = simulate_cohort("flag_search_rerank", [req_enabled], catalog)
    assert cohort.total_entities == 1

    diffs = diff_flag_evaluations("flag_search_rerank", [req_enabled], catalog, catalog)
    assert len(diffs) == 1 and not diffs[0].changed
    ndjson = format_exposure_ndjson(cohort.exposure_events)
    assert '"flag_key":"flag_search_rerank"' in ndjson
    chi2 = compute_uniformity_chi_square("s", [f"u-{i}" for i in range(100)], num_bins=5)
    assert chi2 >= 0.0
