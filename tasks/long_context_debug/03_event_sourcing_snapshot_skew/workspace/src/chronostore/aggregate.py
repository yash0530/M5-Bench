"""AccountAggregate state machine and command handler."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import AggregateInvariantError, UnknownEventSchemaError
from .models import Command, EventEnvelope, NewEvent


@dataclass
class AccountAggregate:
    SCHEMA_VERSION = 3

    stream_id: str
    version: int = 0
    available_cents: int = 0
    reserved_cents: int = 0
    currency: str = "USD"
    tier: str = "STANDARD"
    status: str = "UNINITIALIZED"
    recent_command_ids: list[str] = field(default_factory=list)

    def has_processed(self, command_id: str) -> bool:
        return bool(command_id) and command_id in self.recent_command_ids

    def record_command(self, command_id: str, max_window: int = 128) -> None:
        if not command_id or command_id in self.recent_command_ids:
            return
        self.recent_command_ids.append(command_id)
        if len(self.recent_command_ids) > max_window:
            self.recent_command_ids = self.recent_command_ids[-max_window:]

    def to_state_dict(self) -> dict[str, Any]:
        return {
            "available_cents": self.available_cents,
            "reserved_cents": self.reserved_cents,
            "currency": self.currency,
            "tier": self.tier,
            "status": self.status,
        }

    @classmethod
    def from_state_dict(
        cls,
        stream_id: str,
        version: int,
        state: dict[str, Any],
        recent_command_ids: tuple[str, ...] = (),
    ) -> "AccountAggregate":
        return cls(
            stream_id=stream_id,
            version=version,
            available_cents=int(state["available_cents"]),
            reserved_cents=int(state["reserved_cents"]),
            currency=str(state["currency"]),
            tier=str(state["tier"]),
            status=str(state["status"]),
            recent_command_ids=list(recent_command_ids),
        )

    def apply(self, envelope: EventEnvelope) -> None:
        """Apply a current-schema EventEnvelope to aggregate state."""
        et = envelope.event_type
        p = envelope.payload

        if et == "AccountOpened":
            if envelope.schema_version != 3:
                raise UnknownEventSchemaError(f"AccountOpened requires schema v3, got v{envelope.schema_version}")
            self.available_cents = int(p["opening_cents"])
            self.reserved_cents = 0
            self.currency = str(p["currency"])
            self.tier = str(p["tier"])
            self.status = str(p["status"])
        elif et == "FundsDeposited":
            if envelope.schema_version != 2:
                raise UnknownEventSchemaError(f"FundsDeposited requires schema v2, got v{envelope.schema_version}")
            self.available_cents += int(p["amount_cents"])
        elif et == "FundsWithdrawn":
            if envelope.schema_version != 2:
                raise UnknownEventSchemaError(f"FundsWithdrawn requires schema v2, got v{envelope.schema_version}")
            self.available_cents -= int(p["amount_cents"])
        elif et == "FundsReserved":
            if envelope.schema_version != 2:
                raise UnknownEventSchemaError(f"FundsReserved requires schema v2, got v{envelope.schema_version}")
            amt = int(p["amount_cents"])
            self.available_cents -= amt
            self.reserved_cents += amt
        elif et == "FundsReleased":
            amt = int(p["amount_cents"])
            self.reserved_cents -= amt
            self.available_cents += amt
        elif et == "AccountFrozen":
            self.status = "FROZEN"
        elif et == "AuditNoteAdded":
            pass  # Metadata-only audit event; does not alter financial balances
        else:
            raise UnknownEventSchemaError(f"unhandled event type {et!r}")

        self.version = envelope.stream_version
        if envelope.command_id:
            self.record_command(envelope.command_id)

    def decide(self, cmd: Command) -> list[NewEvent]:
        """Validate ``cmd`` against current state and emit current-schema NewEvent objects."""
        if cmd.kind == "OPEN":
            if self.status != "UNINITIALIZED":
                raise AggregateInvariantError("account already opened")
            opening = int(cmd.params.get("opening_cents", 0))
            if opening < 0:
                raise AggregateInvariantError("opening_cents must be non-negative")
            return [
                NewEvent(
                    event_type="AccountOpened",
                    schema_version=3,
                    payload={
                        "opening_cents": opening,
                        "currency": str(cmd.params.get("currency", "USD")),
                        "tier": str(cmd.params.get("tier", "STANDARD")),
                        "status": "ACTIVE",
                    },
                    command_id=cmd.command_id,
                )
            ]

        if self.status == "UNINITIALIZED":
            raise AggregateInvariantError("account has not been opened")
        if self.status == "FROZEN" and cmd.kind not in ("NOTE",):
            raise AggregateInvariantError("account is frozen")

        if cmd.kind == "DEPOSIT":
            amt = int(cmd.params["amount_cents"])
            if amt <= 0:
                raise AggregateInvariantError("deposit amount must be positive")
            return [
                NewEvent(
                    event_type="FundsDeposited",
                    schema_version=2,
                    payload={"amount_cents": amt},
                    command_id=cmd.command_id,
                )
            ]

        if cmd.kind == "WITHDRAW":
            amt = int(cmd.params["amount_cents"])
            if amt <= 0:
                raise AggregateInvariantError("withdraw amount must be positive")
            if amt > self.available_cents:
                raise AggregateInvariantError("insufficient available funds")
            return [
                NewEvent(
                    event_type="FundsWithdrawn",
                    schema_version=2,
                    payload={"amount_cents": amt},
                    command_id=cmd.command_id,
                )
            ]

        if cmd.kind == "RESERVE":
            amt = int(cmd.params["amount_cents"])
            if amt <= 0:
                raise AggregateInvariantError("reserve amount must be positive")
            if amt > self.available_cents:
                raise AggregateInvariantError("insufficient available funds to reserve")
            return [
                NewEvent(
                    event_type="FundsReserved",
                    schema_version=2,
                    payload={"amount_cents": amt},
                    command_id=cmd.command_id,
                )
            ]

        if cmd.kind == "RELEASE":
            amt = int(cmd.params["amount_cents"])
            if amt <= 0 or amt > self.reserved_cents:
                raise AggregateInvariantError("invalid release amount")
            return [
                NewEvent(
                    event_type="FundsReleased",
                    schema_version=1,
                    payload={"amount_cents": amt},
                    command_id=cmd.command_id,
                )
            ]

        if cmd.kind == "FREEZE":
            return [
                NewEvent(
                    event_type="AccountFrozen",
                    schema_version=1,
                    payload={"reason": str(cmd.params.get("reason", "compliance"))},
                    command_id=cmd.command_id,
                )
            ]

        if cmd.kind == "NOTE":
            return [
                NewEvent(
                    event_type="AuditNoteAdded",
                    schema_version=1,
                    payload={"note": str(cmd.params.get("note", ""))},
                    command_id=cmd.command_id,
                )
            ]

        raise AggregateInvariantError(f"unknown command kind {cmd.kind!r}")
