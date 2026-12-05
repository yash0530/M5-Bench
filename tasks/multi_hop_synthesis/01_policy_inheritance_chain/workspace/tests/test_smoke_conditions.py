"""Smoke tests for basic ABAC condition operators and combinators."""
from __future__ import annotations

from aegis_iam import Principal, RequestContext, TruthValue, evaluate_condition


def test_smoke_condition_all_any_and_string_equals():
    req = RequestContext(
        principal=Principal("carol", "111122223333"),
        action="s3:GetObject",
        resource="s3:111122223333:us-east-1:analytics/data.csv",
        timestamp_utc=1_700_000_500,
        attributes={
            "env": "prod",
            "tier": 2,
            "tags": {"team": "finops", "classification": "internal"},
        },
    )
    cond = {
        "all_of": [
            {"op": "string_equals", "key": "env", "value": "prod"},
            {"op": "numeric_lte", "key": "tier", "value": 3},
            {"op": "tag_subset", "key": "tags", "value": {"team": "finops"}},
            {"op": "time_window_utc", "value": {"start": 1_700_000_000, "end": 1_700_001_000}},
        ]
    }
    assert evaluate_condition(cond, req) is TruthValue.TRUE

    false_cond = {
        "any_of": [
            {"op": "string_equals", "key": "env", "value": "staging"},
            {"op": "numeric_gte", "key": "tier", "value": 5},
        ]
    }
    assert evaluate_condition(false_cond, req) is TruthValue.FALSE
