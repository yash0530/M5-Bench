"""Hidden ground-truth cross-module verification tests for PrismFlag."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from prism_flag import (
    BUCKET_SCALE,
    FlagCatalog,
    FlagDefinition,
    FlagEvalRequest,
    FlagPrerequisite,
    RolloutAllocation,
    SaltMigrationConfig,
    SegmentCycleError,
    SegmentDefinition,
    StickyOverride,
    StickyOverrideStore,
    TargetingRule,
    allocate_rollout,
    compare_semver,
    compute_bucket,
    evaluate_flag,
    evaluate_segment,
    load_catalog,
    load_segments,
    resolve_effective_salt,
)


SPECS_DIR = Path.cwd() / "specs"


def test_hop1_sha256_64bit_bucketing_boundaries_and_salt_migration():
    digest = hashlib.sha256(b"salt-a:user-99").digest()
    expected_bucket = int.from_bytes(digest[:8], "big") % BUCKET_SCALE
    assert compute_bucket("salt-a", "user-99") == expected_bucket
    assert compute_bucket("ab", "cd") != compute_bucket("a", "bcd")

    alloc = RolloutAllocation((("a", 25_000), ("b", 25_000)), fallback_variation="ctrl")
    assert allocate_rollout(alloc, 24_999) == "a"
    assert allocate_rollout(alloc, 25_000) == "b"
    assert allocate_rollout(alloc, 50_000) == "ctrl"

    cfg = SaltMigrationConfig(
        old_salt="old-s",
        new_salt="new-s",
        phase="DUAL_MIGRATION",
        migration_cutoff_ts=2000,
        preserve_exposed_cohort=True,
        exposed_rollout_pct=40_000,
    )
    # Find an entity whose old_bucket < 40_000 and one with old_bucket >= 40_000
    exposed_id = next(f"e-{i}" for i in range(500) if compute_bucket("old-s", f"e-{i}") < 40_000)
    unexposed_id = next(f"e-{i}" for i in range(500) if compute_bucket("old-s", f"e-{i}") >= 40_000)

    salt_exp, b_exp = resolve_effective_salt("default", exposed_id, cfg, 1999)
    assert salt_exp == "old-s"
    assert b_exp == compute_bucket("old-s", exposed_id)

    salt_unexp, _ = resolve_effective_salt("default", unexposed_id, cfg, 1999)
    assert salt_unexp == "new-s"

    # Exact cutoff boundary >= 2000 switches everyone to new_salt
    salt_cut, _ = resolve_effective_salt("default", exposed_id, cfg, 2000)
    assert salt_cut == "new-s"


def test_hop2_segment_diamond_dag_exclusion_precedence_and_semver():
    segments = load_segments(SPECS_DIR / "segments.json")

    # SemVer 2.0.0 numeric & prerelease ordering
    assert compare_semver("1.10.0", "1.2.0") == 1
    assert compare_semver("2.10.0", "2.10.0-rc.1") == 1
    assert compare_semver("2.10.0-alpha.2", "2.10.0-alpha.10") == -1
    assert compare_semver("2.10.0-1", "2.10.0-alpha") == -1
    assert compare_semver("2.10.0+build.1", "2.10.0+build.99") == 0

    # Valid diamond DAG: beta-enterprise -> enterprise-tier -> sanctioned-orgs AND beta-enterprise -> sanctioned-orgs
    req_ok = FlagEvalRequest(
        "prod",
        "usr-ent-ok",
        1_700_000_000,
        attributes={"country": "US", "plan": "enterprise", "app_version": "2.10.0"},
    )
    assert evaluate_segment("beta-enterprise", req_ok, segments) is True

    # Exclusion wins over included_ids: usr-beta-override is in beta-enterprise.included_ids,
    # yet country="XX" puts them in sanctioned-orgs (exclude_segments)
    req_excluded = FlagEvalRequest(
        "prod",
        "usr-beta-override",
        1_700_000_000,
        attributes={"country": "XX", "plan": "enterprise", "app_version": "3.0.0"},
    )
    assert evaluate_segment("beta-enterprise", req_excluded, segments) is False

    # True cycle raises SegmentCycleError
    cyclic = {
        "s1": SegmentDefinition("s1", include_segments=("s2",)),
        "s2": SegmentDefinition("s2", include_segments=("s1",)),
    }
    with pytest.raises(SegmentCycleError):
        evaluate_segment("s1", req_ok, cyclic)


def test_hop3_sticky_env_isolation_ttl_stale_var_and_cutover():
    flag = FlagDefinition(
        flag_key="f_mig",
        enabled=True,
        variations=("off", "v1", "v2"),
        off_variation="off",
        default_variation="off",
        fallthrough_rollout=RolloutAllocation((("v1", 50_000), ("v2", 50_000)), fallback_variation="off"),
        salt_migration=SaltMigrationConfig(
            old_salt="s-old",
            new_salt="s-new",
            phase="DUAL_MIGRATION",
            migration_cutoff_ts=5000,
            preserve_exposed_cohort=True,
            exposed_rollout_pct=100_000,
            honor_sticky_after_cutover=False,
        ),
    )
    catalog = FlagCatalog(flags={"f_mig": flag})
    store = StickyOverrideStore((
        StickyOverride("staging", "f_mig", "u1", "v2", expires_at_utc=4500, pinned_salt_version="s-old"),
        StickyOverride("prod", "f_mig", "u2", "deleted_var", expires_at_utc=6000),
    ))

    # staging sticky must NOT leak into prod
    d_prod = evaluate_flag("f_mig", FlagEvalRequest("prod", "u1", 4500), catalog, store)
    assert d_prod.reason != "sticky_override"

    # exact TTL boundary <= 4500 active in staging
    d_stg = evaluate_flag("f_mig", FlagEvalRequest("staging", "u1", 4500), catalog, store)
    assert d_stg.variation_key == "v2"
    assert d_stg.reason == "sticky_override"

    # at cutover (>= 5000) with honor_sticky_after_cutover=False, old-salt sticky ignored
    store.put(StickyOverride("staging", "f_mig", "u1", "v2", expires_at_utc=9999, pinned_salt_version="s-old"))
    d_cut = evaluate_flag("f_mig", FlagEvalRequest("staging", "u1", 5000), catalog, store)
    assert d_cut.reason == "fallthrough_rollout"
    assert d_cut.trace.salt_used == "s-new"

    # stale deleted variation ignored -> falls through
    d_stale = evaluate_flag("f_mig", FlagEvalRequest("prod", "u2", 4000), catalog, store)
    assert d_stale.variation_key in ("v1", "v2")
    assert d_stale.reason == "fallthrough_rollout"


def test_hop4_prereq_before_overrides_cycle_fallback_and_bucket_by():
    catalog = load_catalog(SPECS_DIR)
    store = StickyOverrideStore((
        StickyOverride("prod", "flag_checkout_v3", "usr-embargo-9", "v3_b"),
    ))

    # usr-embargo-9 is in sanctioned-orgs -> flag_payments_grpc evaluates to disabled ->
    # prerequisite MUST defeat sticky_override AND force_override!
    req_fail_prereq = FlagEvalRequest(
        environment="prod",
        entity_id="usr-embargo-9",
        timestamp_utc=1_700_000_000,
        attributes={"country": "US", "plan": "enterprise", "app_version": "2.12.0"},
        force_overrides={"flag_checkout_v3": "v3_a"},
    )
    d_prereq = evaluate_flag("flag_checkout_v3", req_fail_prereq, catalog, store)
    assert d_prereq.variation_key == "legacy"
    assert d_prereq.reason == "prerequisite_failed"

    # Prerequisite cycle fallback (mutual cycle must not RecursionError!)
    f_a = FlagDefinition("fa", True, ("off", "on"), "off", "on", prerequisites=(FlagPrerequisite("fb", "on"),))
    f_b = FlagDefinition("fb", True, ("off", "on"), "off", "on", prerequisites=(FlagPrerequisite("fa", "on"),))
    cyc_cat = FlagCatalog(flags={"fa": f_a, "fb": f_b})
    d_cyc = evaluate_flag("fa", FlagEvalRequest("prod", "u1", 1_700_000_000), cyc_cat)
    assert d_cyc.variation_key == "off"
    assert d_cyc.reason == "prerequisite_cycle_fallback"
    assert d_cyc.trace.cycle_detected is True

    # Diamond prerequisite is valid (not a cycle)
    f_core = FlagDefinition("fcore", True, ("off", "on"), "off", "on")
    f_left = FlagDefinition("fleft", True, ("off", "on"), "off", "on", prerequisites=(FlagPrerequisite("fcore", "on"),))
    f_right = FlagDefinition("fright", True, ("off", "on"), "off", "on", prerequisites=(FlagPrerequisite("fcore", "on"),))
    f_top = FlagDefinition("ftop", True, ("off", "on"), "off", "on", prerequisites=(FlagPrerequisite("fleft", "on"), FlagPrerequisite("fright", "on")))
    dia_cat = FlagCatalog(flags={"fcore": f_core, "fleft": f_left, "fright": f_right, "ftop": f_top})
    d_dia = evaluate_flag("ftop", FlagEvalRequest("prod", "u1", 1_700_000_000), dia_cat)
    assert d_dia.variation_key == "on"
    assert d_dia.trace.cycle_detected is False

    # Rule bucket_by='org_id' buckets by org_id, NOT entity_id; and missing org_id skips rule rollout
    req_org = FlagEvalRequest(
        environment="prod",
        entity_id="usr-ent-ok",
        timestamp_utc=1_782_000_000,
        attributes={
            "country": "US",
            "plan": "enterprise",
            "app_version": "3.5.0",
            "platform": "ios",
            "org_id": "org-acme-9",
        },
    )
    d_org = evaluate_flag("flag_checkout_v3", req_org, catalog)
    assert d_org.reason == "rule_match"
    assert d_org.trace.matched_rule_id == "canary-org-ab"
    assert d_org.trace.bucket == compute_bucket("checkout-v3-2026", "org-acme-9")
