# LedgerFlow Protocol & Invariant Specification

This specification is normative for `codec.py`, `checkpoint.py`, and `reconcile.py`.

## 1. Idempotency & Duplicate Prevention

Each `ShardJournal` enforces uniqueness of `(shard_id, idempotency_key)` when
`idempotency_key` is non-empty:
- Re-submitting an entry with the exact same `idempotency_key` and identical
  canonical digest MUST return the existing committed `JournalEntry` idempotently.
- Re-submitting an existing `idempotency_key` with a different payload MUST raise
  `IdempotencyConflictError`.

## 2. Canonical Entry Serialization & Merkle Digests (`codec.py`)

`canonical_entry_dict(entry)` produces a JSON-serializable dictionary used as the
input to `entry_digest(entry)` and `compute_merkle_root(entries)`.

### Mandatory Fields

The canonical entry dictionary MUST include every field that affects accounting
identity or epoch/reversal semantics:
- `entry_id`
- `shard_id`
- `epoch`
- `seq`
- `idempotency_key`
- `transfer_id` (or `null`)
- `leg_role` (`leg_role.value` or `null`)
- `from_shard` (or `null`)
- `to_shard` (or `null`)
- `is_reversal` (boolean)
- `postings` (canonical list)

### Canonical Posting Order

Because callers may construct equivalent entries with postings in different
orders, `sort_postings(postings)` MUST establish a **total order** over all
distinct posting attributes:

```
sort_key(p) = (p.account_id, p.currency, p.side.value, p.amount_minor, p.memo)
```

Sorting only by `(p.account_id, p.amount_minor)` is **invalid**: two postings on
the same account for equal numeric amounts in different currencies (e.g., `USD 500`
vs `EUR 500`) or opposite sides (`DEBIT` vs `CREDIT`) would tie and remain
order-dependent, causing non-deterministic Merkle roots when postings are reordered.

### Merkle Root Calculation

- Leaves are `bytes.fromhex(entry_digest(e))` in the deterministic order of the
  checkpointed entry sequence (sorted by `e.seq` ascending).
- Empty entry list yields `SHA256(b"LEDGERFLOW_EMPTY_MERKLE")`.
- Internal nodes hash `b"\x01" + left_digest + right_digest` (and leaves are
  domain-separated with `b"\x00" + canonical_json_bytes`).
- Odd node counts duplicate the trailing node at that level before pairing.

## 3. Epoch Checkpoints (`checkpoint.py`)

`build_checkpoint(journal, target_epoch)` constructs a `ShardCheckpoint` sealing
all entries on `journal` that belong to `epoch <= target_epoch`:

1. **Exact Inclusion Predicate**:
   The checkpoint MUST include **all and only** entries `e` in `journal` with
   `e.epoch <= target_epoch`, ordered by `e.seq` ascending.
2. **No Sequence-Prefix Leakage**:
   Because late-arriving `epoch = E` entries can commit with `seq` higher than
   an already-committed `epoch = E + 1` entry, filtering by `e.seq <= cutoff_seq`
   (where `cutoff_seq = max(e.seq for e in entries if e.epoch <= target_epoch)`)
   is **forbidden**: it would leak `epoch > target_epoch` entries into the
   `target_epoch` checkpoint's `merkle_root`, `entry_count`, `net_by_currency`,
   and `account_balances`.
3. **Checkpoint Fields**:
   - `cutoff_seq`: maximum `e.seq` among included entries (`0` if none).
   - `entry_count`: exact number of included entries.
   - `merkle_root`: Merkle root over the exact list of included entries.
   - `account_balances`: per-`(account_id, currency)` signed net balance over
     included entries (`CREDIT` positive or `DEBIT` negative per signed transit/liability
     accounting — specifically `DEBIT` adds `+amount_minor` for `ASSET`/`EXPENSE`,
     and `net_by_currency` tracks gross `DEBIT` volume per currency as well as
     `transit_net_by_currency` tracking net `CREDIT - DEBIT` across `TRANSIT` accounts).
4. **Verification (`verify_checkpoint`)**:
   Must recompute the expected checkpoint for `checkpoint.epoch` using the exact
   `e.epoch <= checkpoint.epoch` rule and verify `cutoff_seq`, `entry_count`,
   `merkle_root`, `account_balances`, and `transit_net_by_currency`. Any mismatch
   raises `CheckpointDigestError`.

## 4. Cross-Shard Reconciliation (`reconcile.py`)

`reconcile_epoch(journals, checkpoints, target_epoch, allow_in_flight=True)`
reconciles cross-shard transfers up to `target_epoch`:

1. **Checkpoint Verification**:
   Every shard present in `journals` must have a matching `ShardCheckpoint` for
   `target_epoch` in `checkpoints`, and `verify_checkpoint(journal, ckpt)` must
   pass before leg pairing begins.
2. **Epoch Scoping**:
   Only cross-shard entries with `e.epoch <= target_epoch` participate in
   reconciliation at `target_epoch`. An entry or reversal committed in
   `epoch = target_epoch + 1` MUST NOT affect reconciliation at `target_epoch`.
3. **Independent Pairing of Original vs. Reversal Legs**:
   For each `transfer_id`, original legs (`is_reversal=False`) and reversal legs
   (`is_reversal=True`) MUST be tracked separately:
   - **Original Pair (`is_reversal=False`)**:
     - Must have matching `(currency, amount_minor, from_shard, to_shard)` on
       both `OUTBOUND` (`from_shard`) and `INBOUND` (`to_shard`). Any field
       mismatch is a `Discrepancy(kind="LEG_MISMATCH")`.
     - Duplicate `OUTBOUND` or duplicate `INBOUND` original legs for the same
       `transfer_id` produce `Discrepancy(kind="DUPLICATE_LEG")`.
     - `OUTBOUND` present without `INBOUND` (as of `target_epoch`):
       transfer is **in flight** (`in_flight_transfers`). If `allow_in_flight`
       is `False`, also emit `Discrepancy(kind="UNSETTLED_OUTBOUND")`.
     - `INBOUND` present without `OUTBOUND` (as of `target_epoch`):
       ALWAYS emits `Discrepancy(kind="UNMATCHED_INBOUND")` — funds cannot be
       credited on `to_shard` without an origin on `from_shard`.
   - **Reversal Pair (`is_reversal=True`)**:
     - A reversal on a shard requires the corresponding original leg on that
       same shard (`OUTBOUND` reversal requires `OUTBOUND` original; `INBOUND`
       reversal requires `INBOUND` original). Missing original raises
       `Discrepancy(kind="ORPHAN_REVERSAL")`.
     - Metadata `(currency, amount_minor, from_shard, to_shard)` on reversal
       must match the original leg (`Discrepancy(kind="LEG_MISMATCH")` otherwise).
     - `OUTBOUND` reversal present without `INBOUND` reversal (as of
       `target_epoch`): reversal is **in flight** (`in_flight_reversals`, and
       `Discrepancy(kind="UNSETTLED_REVERSAL")` if `not allow_in_flight`).
     - `INBOUND` reversal present without `OUTBOUND` reversal (as of
       `target_epoch`): ALWAYS emits `Discrepancy(kind="UNMATCHED_INBOUND_REVERSAL")`.
4. **Net Transit Invariant**:
   For every `(from_shard, to_shard, currency)`, the sum of `transit_net` across
   all shards' `target_epoch` checkpoints MUST equal the signed sum of
   `in_flight_transfers` minus `in_flight_reversals` when `discrepancies` is empty.
