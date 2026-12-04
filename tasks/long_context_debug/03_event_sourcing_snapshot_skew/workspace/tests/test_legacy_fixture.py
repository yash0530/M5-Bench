"""Tests for loading legacy JSON fixtures and store integrity checks."""
from pathlib import Path

from chronostore import replay_from_scratch
from chronostore.audit_log import verify_store_integrity
from chronostore.replay_cli import load_fixture_into_store


def test_load_fixture_v2_stream_and_store_integrity():
    fixture = Path(__file__).resolve().parents[1] / "specs" / "sample_legacy_stream.json"
    store = load_fixture_into_store(fixture)
    rep = verify_store_integrity(store)
    assert rep.contiguous_global
    assert rep.contiguous_streams
    assert rep.total_streams == 2

    # legacy-002 starts at AccountOpened v2 (single hop v2->v3)
    agg = replay_from_scratch(store, "legacy-002")
    assert agg.version == 2
    assert agg.currency == "EUR"
    assert agg.available_cents == 14500
    assert agg.tier == "STANDARD"
    assert agg.status == "ACTIVE"
