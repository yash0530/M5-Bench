"""Event-sourced cross-account transfer saga coordinator."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .errors import AggregateInvariantError
from .models import Command
from .repository import AccountRepository


class TransferOutcome(str, Enum):
    COMPLETED = "COMPLETED"
    COMPENSATED = "COMPENSATED"
    REJECTED = "REJECTED"


@dataclass(frozen=True)
class TransferSagaResult:
    transfer_id: str
    source_stream: str
    dest_stream: str
    amount_cents: int
    outcome: TransferOutcome
    reason: str = ""


class TransferSagaCoordinator:
    """Orchestrates two-account transfers with compensating release on failure."""

    def __init__(self, repo: AccountRepository) -> None:
        self.repo = repo

    def transfer(
        self,
        *,
        transfer_id: str,
        source_stream: str,
        dest_stream: str,
        amount_cents: int,
        include_audit_notes: bool = True,
    ) -> TransferSagaResult:
        if source_stream == dest_stream:
            raise ValueError("source_stream and dest_stream must be distinct")
        if amount_cents <= 0:
            raise ValueError("amount_cents must be strictly positive")

        try:
            self.repo.execute(
                Command(
                    command_id=f"saga:{transfer_id}:reserve",
                    stream_id=source_stream,
                    kind="RESERVE",
                    params={"amount_cents": amount_cents},
                )
            )
        except AggregateInvariantError as exc:
            return TransferSagaResult(
                transfer_id=transfer_id,
                source_stream=source_stream,
                dest_stream=dest_stream,
                amount_cents=amount_cents,
                outcome=TransferOutcome.REJECTED,
                reason=str(exc),
            )

        try:
            self.repo.execute(
                Command(
                    command_id=f"saga:{transfer_id}:deposit",
                    stream_id=dest_stream,
                    kind="DEPOSIT",
                    params={"amount_cents": amount_cents},
                )
            )
        except AggregateInvariantError as exc:
            self.repo.execute(
                Command(
                    command_id=f"saga:{transfer_id}:compensate",
                    stream_id=source_stream,
                    kind="RELEASE",
                    params={"amount_cents": amount_cents},
                )
            )
            return TransferSagaResult(
                transfer_id=transfer_id,
                source_stream=source_stream,
                dest_stream=dest_stream,
                amount_cents=amount_cents,
                outcome=TransferOutcome.COMPENSATED,
                reason=str(exc),
            )

        # Finalize source settlement (release hold + withdraw)
        self.repo.execute(
            Command(
                command_id=f"saga:{transfer_id}:release_settle",
                stream_id=source_stream,
                kind="RELEASE",
                params={"amount_cents": amount_cents},
            )
        )
        self.repo.execute(
            Command(
                command_id=f"saga:{transfer_id}:withdraw_settle",
                stream_id=source_stream,
                kind="WITHDRAW",
                params={"amount_cents": amount_cents},
            )
        )

        if include_audit_notes:
            self.repo.execute(
                Command(
                    command_id=f"saga:{transfer_id}:note_src",
                    stream_id=source_stream,
                    kind="NOTE",
                    params={"note": f"transfer_out:{transfer_id}:{dest_stream}:{amount_cents}"},
                )
            )
            self.repo.execute(
                Command(
                    command_id=f"saga:{transfer_id}:note_dst",
                    stream_id=dest_stream,
                    kind="NOTE",
                    params={"note": f"transfer_in:{transfer_id}:{source_stream}:{amount_cents}"},
                )
            )

        return TransferSagaResult(
            transfer_id=transfer_id,
            source_stream=source_stream,
            dest_stream=dest_stream,
            amount_cents=amount_cents,
            outcome=TransferOutcome.COMPLETED,
        )
