"""Smoke tests for basic URN and action matching."""
from __future__ import annotations

from aegis_iam import match_action, match_resource, pattern_specificity


def test_smoke_basic_action_and_resource_matches():
    assert match_action("s3:GetObject", "s3:GetObject")
    assert match_action("s3:Get*", "s3:GetObject")
    assert not match_action("s3:PutObject", "s3:GetObject")

    assert match_resource(
        "s3:111122223333:us-east-1:analytics/*",
        "s3:111122223333:us-east-1:analytics/q1.parquet",
    )
    assert pattern_specificity("s3:111:us-east-1:a") > pattern_specificity("s3:111:us-east-1:*")
