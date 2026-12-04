"""Event schema upcasting pipeline."""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable

from .models import EventEnvelope

UpcastFn = Callable[[dict[str, Any]], dict[str, Any]]


class UpcasterChain:
    """Registry of stepwise event schema migrations ``(event_type, from_ver) -> (to_ver, fn)``."""

    def __init__(self) -> None:
        self._steps: dict[tuple[str, int], tuple[int, UpcastFn]] = {}

    def register(
        self,
        event_type: str,
        from_version: int,
        to_version: int,
        fn: UpcastFn,
    ) -> None:
        if to_version <= from_version:
            raise ValueError("to_version must be strictly greater than from_version")
        self._steps[(event_type, from_version)] = (to_version, fn)

    def has_step(self, event_type: str, version: int) -> bool:
        return (event_type, version) in self._steps

    def upcast(self, envelope: EventEnvelope) -> EventEnvelope:
        """Upgrade ``envelope`` to the latest registered schema version."""
        key = (envelope.event_type, envelope.schema_version)
        if key not in self._steps:
            return envelope
        # BUG: Applies only a single hop instead of looping multi-hop (e.g., v1 -> v2 -> v3),
        # and passes the stored payload dict directly so handlers that mutate in-place
        # corrupt the original EventEnvelope inside the store!
        to_ver, fn = self._steps[key]
        new_payload = fn(envelope.payload)
        return replace(envelope, schema_version=to_ver, payload=new_payload)

    def upcast_all(self, envelopes: list[EventEnvelope] | tuple[EventEnvelope, ...]) -> list[EventEnvelope]:
        return [self.upcast(e) for e in envelopes]


def default_upcaster_chain() -> UpcasterChain:
    """Build the standard AccountAggregate event migration chain matching specs/migrations.json."""
    chain = UpcasterChain()

    def _open_v1_to_v2(p: dict[str, Any]) -> dict[str, Any]:
        # Intentionally mutates p when caller didn't copy!
        p["opening_cents"] = p.pop("initial_balance", p.get("opening_cents", 0))
        p.setdefault("currency", "USD")
        return p

    def _open_v2_to_v3(p: dict[str, Any]) -> dict[str, Any]:
        p.setdefault("tier", "STANDARD")
        p.setdefault("status", "ACTIVE")
        return p

    def _deposit_v1_to_v2(p: dict[str, Any]) -> dict[str, Any]:
        p["amount_cents"] = p.pop("amount", p.get("amount_cents", 0))
        return p

    def _withdraw_v1_to_v2(p: dict[str, Any]) -> dict[str, Any]:
        p["amount_cents"] = p.pop("amount", p.get("amount_cents", 0))
        return p

    def _reserve_v1_to_v2(p: dict[str, Any]) -> dict[str, Any]:
        p["amount_cents"] = p.pop("hold_amount", p.get("amount_cents", 0))
        return p

    chain.register("AccountOpened", 1, 2, _open_v1_to_v2)
    chain.register("AccountOpened", 2, 3, _open_v2_to_v3)
    chain.register("FundsDeposited", 1, 2, _deposit_v1_to_v2)
    chain.register("FundsWithdrawn", 1, 2, _withdraw_v1_to_v2)
    chain.register("FundsReserved", 1, 2, _reserve_v1_to_v2)
    return chain
