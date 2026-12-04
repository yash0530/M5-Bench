# LedgerFlow — Distributed Multi-Shard Settlement Ledger

`ledgerflow` is an offline settlement ledger and cross-shard reconciliation engine
designed for deterministic, double-entry financial accounting across sharded
clearing partitions.

## Architecture Overview

LedgerFlow separates transaction recording from cross-shard settlement verification:

1. **Per-Shard Append-Only Journals** (`ledgerflow.journal`):
   Each shard maintains an ordered sequence of `JournalEntry` commits (`seq = 1, 2, ...`).
   Every entry must satisfy double-entry zero-sum conservation **per currency** and
   is deduplicated by `(shard_id, idempotency_key)`.

2. **Canonical Wire Codec & Merkle Digests** (`ledgerflow.codec`):
   Entries and checkpoints are serialized deterministically and hashed into SHA-256
   Merkle trees so any replica or auditor can verify checkpoint integrity without
   re-running clearing logic.

3. **FX Conversion & Hamilton Penny Allocation** (`ledgerflow.clearing`):
   Multi-currency splits and fee schedules use exact integer minor-unit arithmetic
   with deterministic largest-remainder rounding, backed by `specs/currencies.json`.

4. **Epoch Checkpoints** (`ledgerflow.checkpoint`):
   At each settlement epoch boundary `E`, every shard emits a `ShardCheckpoint`
   sealing all entries belonging to `epoch <= E` with balance snapshots and a
   canonical Merkle root.

5. **Cross-Shard Reconciliation & Audit** (`ledgerflow.reconcile`, `ledgerflow.audit`):
   Correlates outbound and inbound cross-shard legs (and compensating reversals)
   up to a target epoch `E`, verifies shard checkpoints against underlying journals,
   and produces a `ReconciliationReport` enumerating in-flight obligations and
   integrity discrepancies.

## Running Tests

```bash
pytest -q
```

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — module boundaries, account types, and data flow
- [docs/PROTOCOL_SPEC.md](docs/PROTOCOL_SPEC.md) — canonical serialization, epoch checkpoints, and reconciliation invariants
- [specs/currencies.json](specs/currencies.json) — supported ISO currency exponents and settlement windows
