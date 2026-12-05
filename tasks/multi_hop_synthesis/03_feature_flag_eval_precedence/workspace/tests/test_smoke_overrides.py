"""Smoke tests for basic sticky override persistence and kill-switch dominance."""
from __future__ import annotations

from prism_flag import FlagCatalog, FlagDefinition, FlagEvalRequest, StickyOverride, StickyOverrideStore, evaluate_flag


def test_smoke_sticky_override_and_kill_switch():
    flag_on = FlagDefinition(
        flag_key="f1",
        enabled=True,
        variations=("off", "on"),
        off_variation="off",
        default_variation="off",
    )
    flag_off = FlagDefinition(
        flag_key="f2",
        enabled=False,
        variations=("off", "on"),
        off_variation="off",
        default_variation="off",
    )
    catalog = FlagCatalog(flags={"f1": flag_on, "f2": flag_off})
    store = StickyOverrideStore((
        StickyOverride("prod", "f1", "u1", "on"),
        StickyOverride("prod", "f2", "u1", "on"),
    ))
    req = FlagEvalRequest("prod", "u1", 1_700_000_000)

    d1 = evaluate_flag("f1", req, catalog, store)
    assert d1.variation_key == "on"
    assert d1.reason == "sticky_override"

    d2 = evaluate_flag("f2", req, catalog, store)
    assert d2.variation_key == "off"
    assert d2.reason == "flag_disabled"
