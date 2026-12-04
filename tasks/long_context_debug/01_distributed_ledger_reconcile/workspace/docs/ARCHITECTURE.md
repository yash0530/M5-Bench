# LedgerFlow Architecture

## 1. Domain Model & Double-Entry Invariants

LedgerFlow models a partitioned clearing house made up of independent shards
(`"shard-us"`, `"shard-eu"`, `"shard-apac"`, etc.). Every financial state change
is recorded as an immutable `JournalEntry` composed of two or more `Posting` rows.

### Account Classes

Each `Account` belongs to one of five standard accounting categories:

| `AccountType` | Normal Side | Examples |
| --- | --- | --- |
| `ASSET` | `DEBIT` | `cash:custody`, `nostro:jpm` |
| `LIABILITY` | `CREDIT` | `customer:alice`, `merchant:acme` |
| `EQUITY` | `CREDIT` | `capital:reserve` |
| `REVENUE` | `CREDIT` | `fee:fx_spread` |
| `EXPENSE` | `DEBIT` | `cost:wire_network` |
| `TRANSIT` | `DEBIT` / `CREDIT` | `transit:USD:shard-us->shard-eu` |

All monetary values are represented strictly as **non-negative integer minor units**
(`amount_minor > 0`) paired with an explicit `Side` (`DEBIT` or `CREDIT`) and an
ISO-4217 currency code (`currency`). Floating-point numbers are never used inside
journal postings or balance accumulators.

### Per-Currency Zero-Sum Conservation

Within any single `JournalEntry`, postings may span multiple currencies (for example,
an FX conversion entry touching `USD` and `EUR` alongside a `house:fx_position`
bridge). Regardless of how many currencies appear, **each currency independently**
must balance to zero:

$$\sum_{p \in \text{entry},\, p.\text{currency}=c,\, p.\text{side}=\text{DEBIT}} p.\text{amount\_minor} \;=\; \sum_{p \in \text{entry},\, p.\text{currency}=c,\, p.\text{side}=\text{CREDIT}} p.\text{amount\_minor}$$

`ShardJournal.append()` enforces this invariant before assigning a sequence
number `seq` and committing the entry.

## 2. Cross-Shard Settlement Mechanics

A customer transfer from account `A` on `shard-a` to account `B` on `shard-b`
cannot mutate both shard journals in a single local lock. Instead, `ledgerflow.clearing`
splits the transfer into two correlated `JournalEntry` legs linked by a shared
`transfer_id`:

1. **Outbound Leg** (committed on `from_shard` with `leg_role = LegRole.OUTBOUND`):
   - `DEBIT` customer/source account on `from_shard`
   - `CREDIT` `transit:<CCY>:<from_shard>-><to_shard>` on `from_shard`
2. **Inbound Leg** (committed on `to_shard` with `leg_role = LegRole.INBOUND`):
   - `DEBIT` `transit:<CCY>:<from_shard>-><to_shard>` on `to_shard`
   - `CREDIT` customer/destination account on `to_shard`

Notice that each shard remains locally balanced! Across the global cluster, the
`CREDIT` on `from_shard`'s transit account and the `DEBIT` on `to_shard`'s
transit account cancel out once both legs are settled. Any difference represents
funds currently **in flight** (or an integrity anomaly if an inbound leg exists
without an outbound origin).

### Compensating Reversals

Committed entries are never deleted or mutated. To cancel a cross-shard transfer,
a compensating entry is committed with the **same** `transfer_id` and
`is_reversal = True`:

- **Outbound Reversal** (`from_shard`, `leg_role = LegRole.OUTBOUND`, `is_reversal = True`):
  `DEBIT` `transit:<CCY>:<from_shard>-><to_shard>`, `CREDIT` source account.
- **Inbound Reversal** (`to_shard`, `leg_role = LegRole.INBOUND`, `is_reversal = True`):
  `DEBIT` destination account, `CREDIT` `transit:<CCY>:<from_shard>-><to_shard>`.

Reversals may be committed in the same epoch as the original leg or in a later
epoch (e.g., `epoch + 1`).

## 3. Module Responsibilities

```
ledgerflow/
  errors.py      Typed domain exceptions
  models.py      Immutable dataclasses (Posting, JournalEntry, ShardCheckpoint, ...)
  codec.py       Deterministic canonical encoding and SHA-256 Merkle tree digests
  clearing.py    Currency registry, FX conversion, Hamilton allocation, leg builders
  journal.py     Append-only per-shard log, idempotency, balance projection
  checkpoint.py  Epoch-scoped shard checkpoint construction and verification
  reconcile.py   Cross-shard leg pairing, reversal tracking, and epoch reconciliation
  audit.py       Global trial balance and cross-shard conservation checks
  simulator.py   Deterministic multi-shard batch simulation driver
```

## 4. Commit Sequence vs. Settlement Epoch

Each shard journal assigns a strictly monotonic commit sequence number
(`seq = 1, 2, 3, ...`) at append time. However, distributed retries, delayed
settlement confirmations, and late-arriving batch files mean that an entry tagged
with `epoch = E` may be committed **after** another entry tagged with `epoch = E + 1`
has already been appended to the same shard.

Consequently:
- `seq` defines total commit order on a shard.
- `epoch` defines the accounting period to which an entry belongs.
- **Monotonicity between `seq` and `epoch` is NOT guaranteed.** Every subsystem
  that slices or reconciles up to an epoch boundary `E` MUST filter by
  `entry.epoch <= E` rather than assuming `seq` prefixes correspond to epoch prefixes.
