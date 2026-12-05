"""Lock-order inversion and contention interval analyzer for BastionLease.

Protected audit module: inspects WAL records across multiple lock keys to
detect lock-ordering cycles and summarize lease hold durations.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import WALRecordType
from .wal import WriteAheadLog


@dataclass(frozen=True)
class LockContentionStats:
    lock_key: str
    grant_count: int
    renew_count: int
    release_count: int
    expire_count: int
    max_fencing_token: int


def summarize_lock_contention(wal: WriteAheadLog) -> dict[str, LockContentionStats]:
    """Aggregate per-lock WAL lifecycle counters and peak fencing tokens."""
    counts: dict[str, dict[str, int]] = {}
    for rec in wal.records():
        bucket = counts.setdefault(
            rec.lock_key,
            {"grant": 0, "renew": 0, "release": 0, "expire": 0, "max_tok": 0},
        )
        if rec.record_type is WALRecordType.GRANT:
            bucket["grant"] += 1
        elif rec.record_type is WALRecordType.RENEW:
            bucket["renew"] += 1
        elif rec.record_type is WALRecordType.RELEASE:
            bucket["release"] += 1
        elif rec.record_type is WALRecordType.EXPIRE:
            bucket["expire"] += 1
        if rec.fencing_token > bucket["max_tok"]:
            bucket["max_tok"] = rec.fencing_token

    return {
        lk: LockContentionStats(
            lock_key=lk,
            grant_count=v["grant"],
            renew_count=v["renew"],
            release_count=v["release"],
            expire_count=v["expire"],
            max_fencing_token=v["max_tok"],
        )
        for lk, v in sorted(counts.items())
    }


def detect_lock_order_inversions(wal: WriteAheadLog) -> list[tuple[str, str]]:
    """Detect pairs of locks acquired in conflicting nested order by owners."""
    held_by_owner: dict[str, list[str]] = {}
    edges: set[tuple[str, str]] = set()

    for rec in wal.records():
        owner = rec.owner_id or ""
        if rec.record_type is WALRecordType.GRANT:
            cur = held_by_owner.setdefault(owner, [])
            for prev_lock in cur:
                if prev_lock != rec.lock_key:
                    edges.add((prev_lock, rec.lock_key))
            if rec.lock_key not in cur:
                cur.append(rec.lock_key)
        elif rec.record_type in (WALRecordType.RELEASE, WALRecordType.EXPIRE):
            cur = held_by_owner.get(owner, [])
            if rec.lock_key in cur:
                cur.remove(rec.lock_key)

    inversions: list[tuple[str, str]] = []
    for a, b in sorted(edges):
        if a < b and (b, a) in edges:
            inversions.append((a, b))
    return inversions
