"""Tests for single-hop upcasting and custom migration registration."""
from chronostore import EventEnvelope, UpcasterChain, default_upcaster_chain


def test_single_hop_upcasting_deposit_and_withdraw():
    chain = default_upcaster_chain()
    dep = EventEnvelope(
        stream_id="acc-1",
        stream_version=2,
        global_pos=2,
        event_type="FundsDeposited",
        schema_version=1,
        payload={"amount": 500},
    )
    up_dep = chain.upcast(dep)
    assert up_dep.schema_version == 2
    assert up_dep.payload == {"amount_cents": 500}

    wdr = EventEnvelope(
        stream_id="acc-1",
        stream_version=3,
        global_pos=3,
        event_type="FundsWithdrawn",
        schema_version=1,
        payload={"amount": 150},
    )
    up_wdr = chain.upcast(wdr)
    assert up_wdr.schema_version == 2
    assert up_wdr.payload == {"amount_cents": 150}


def test_unregistered_event_passes_through_unchanged():
    chain = UpcasterChain()
    ev = EventEnvelope("s", 1, 1, "CustomEvent", 1, {"k": "v"})
    assert chain.upcast(ev) == ev
