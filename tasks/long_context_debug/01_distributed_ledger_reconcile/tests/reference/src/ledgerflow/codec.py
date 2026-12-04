"""Deterministic canonical encoding and SHA-256 Merkle tree utilities."""
from __future__ import annotations

import hashlib
import json
from typing import Iterable

from .models import JournalEntry, Posting, ShardCheckpoint

EMPTY_MERKLE_SEED = b"LEDGERFLOW_EMPTY_MERKLE"
LEAF_DOMAIN = b"\x00"
NODE_DOMAIN = b"\x01"


def sort_postings(postings: Iterable[Posting]) -> list[Posting]:
    """Order postings canonically so equivalent entries yield identical digests."""
    return sorted(
        postings,
        key=lambda p: (p.account_id, p.currency, p.side.value, p.amount_minor, p.memo),
    )


def canonical_posting_dict(p: Posting) -> dict[str, object]:
    return {
        "account_id": p.account_id,
        "currency": p.currency,
        "side": p.side.value,
        "amount_minor": p.amount_minor,
        "memo": p.memo,
    }


def canonical_entry_dict(entry: JournalEntry) -> dict[str, object]:
    """Build canonical dictionary representation of a JournalEntry."""
    return {
        "entry_id": entry.entry_id,
        "shard_id": entry.shard_id,
        "epoch": entry.epoch,
        "seq": entry.seq,
        "idempotency_key": entry.idempotency_key,
        "transfer_id": entry.transfer_id,
        "leg_role": entry.leg_role.value if entry.leg_role is not None else None,
        "from_shard": entry.from_shard,
        "to_shard": entry.to_shard,
        "is_reversal": entry.is_reversal,
        "postings": [canonical_posting_dict(p) for p in sort_postings(entry.postings)],
        "metadata": [[k, v] for k, v in sorted(entry.metadata)],
    }


def canonical_entry_bytes(entry: JournalEntry) -> bytes:
    payload = canonical_entry_dict(entry)
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def entry_digest(entry: JournalEntry) -> str:
    """Return hex SHA-256 digest of a single JournalEntry (domain-separated)."""
    return hashlib.sha256(LEAF_DOMAIN + canonical_entry_bytes(entry)).hexdigest()


def payload_fingerprint(entry: JournalEntry) -> str:
    """Return sequence-independent payload digest for idempotency checks."""
    d = canonical_entry_dict(entry)
    d.pop("seq", None)
    d.pop("entry_id", None)
    raw = json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(LEAF_DOMAIN + raw).hexdigest()


def compute_merkle_root(entries: Iterable[JournalEntry]) -> str:
    """Compute canonical binary Merkle root over entries sorted by seq ascending."""
    ordered = sorted(entries, key=lambda e: e.seq)
    if not ordered:
        return hashlib.sha256(EMPTY_MERKLE_SEED).hexdigest()

    level: list[bytes] = [bytes.fromhex(entry_digest(e)) for e in ordered]
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        next_level: list[bytes] = []
        for i in range(0, len(level), 2):
            next_level.append(hashlib.sha256(NODE_DOMAIN + level[i] + level[i + 1]).digest())
        level = next_level
    return level[0].hex()


def canonical_checkpoint_bytes(ckpt: ShardCheckpoint) -> bytes:
    """Serialize a ShardCheckpoint deterministically for external attestation."""
    balances = [
        [acct, ccy, bal]
        for (acct, ccy), bal in sorted(ckpt.account_balances.items(), key=lambda kv: kv[0])
    ]
    payload = {
        "shard_id": ckpt.shard_id,
        "epoch": ckpt.epoch,
        "cutoff_seq": ckpt.cutoff_seq,
        "entry_count": ckpt.entry_count,
        "merkle_root": ckpt.merkle_root,
        "account_balances": balances,
        "gross_volume_by_currency": dict(sorted(ckpt.gross_volume_by_currency.items())),
        "transit_net_by_currency": dict(sorted(ckpt.transit_net_by_currency.items())),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def checkpoint_digest(ckpt: ShardCheckpoint) -> str:
    return hashlib.sha256(b"CKPT\x00" + canonical_checkpoint_bytes(ckpt)).hexdigest()
