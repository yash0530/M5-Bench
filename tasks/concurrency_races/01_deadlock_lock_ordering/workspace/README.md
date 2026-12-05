# escrow

Thread-safe multi-account escrow and atomic batch transfer engine.

## Data Model

- `AccountSnapshot(account_id: str, available: int, escrowed: int)`
  Frozen dataclass representing an account's point-in-time balances.
- `EscrowHold(hold_id: str, payer: str, payee: str, amount: int, status: str)`
  Frozen dataclass where `status` is one of `"HELD"`, `"RELEASED"`, `"REFUNDED"`.
- Exceptions:
  - `AccountNotFoundError(Exception)`
  - `InsufficientFundsError(Exception)`
  - `EscrowError(Exception)`

## Public API (`EscrowLedger`)

- `create_account(account_id: str, initial_balance: int = 0) -> None`
  Creates an account with `available = initial_balance`, `escrowed = 0`.
  Raises `ValueError` if `initial_balance < 0` or `account_id` already exists.
- `deposit(account_id: str, amount: int) -> int`
  Credits `amount` (`> 0`) to `available` and returns the updated `available` balance.
  Raises `ValueError` if `amount <= 0`, `AccountNotFoundError` if unknown.
- `snapshot(account_id: str) -> AccountSnapshot`
  Returns a consistent `AccountSnapshot` for `account_id`.
- `total_system_balance() -> int`
  Returns the exact sum of `(available + escrowed)` across all accounts under a
  consistent global snapshot (never observes torn mid-transfer balances).
- `transfer(from_id: str, to_id: str, amount: int) -> None`
  Atomically moves `amount` (`> 0`) from `from_id.available` to `to_id.available`.
  Raises `ValueError` if `amount <= 0` or `from_id == to_id`,
  `AccountNotFoundError` if either account is missing, or
  `InsufficientFundsError` if `from_id.available < amount`.
- `batch_transfer(legs: Sequence[tuple[str, str, int]]) -> None`
  Atomically executes all `(from_id, to_id, amount)` legs in sequence.
  - All legs must have `amount > 0`, `from_id != to_id`, and existing accounts.
  - Cumulative sequential balances apply across legs within the batch; if any leg
    would drive an account below `0` (or fails validation), **no** leg is committed
    and the ledger state remains completely unchanged.
  - Must acquire all involved account locks in deterministic sorted order (and
    deduplicate repeated accounts) so concurrent overlapping/cyclic batches
    never deadlock.
- `hold_escrow(hold_id: str, payer: str, payee: str, amount: int) -> EscrowHold`
  Atomically reserves `amount` (`> 0`) from `payer.available` into `payer.escrowed`
  under unique `hold_id` (`payer != payee`). Raises `EscrowError` if `hold_id`
  already exists, `ValueError` if `amount <= 0` or `payer == payee`,
  `AccountNotFoundError` if an account is missing, or `InsufficientFundsError`.
- `release_escrow(hold_id: str) -> EscrowHold`
  Atomically moves `amount` from `payer.escrowed` to `payee.available` and
  transitions `status` from `"HELD"` to `"RELEASED"`. Raises `EscrowError` if
  `hold_id` does not exist or is not `"HELD"`.
- `refund_escrow(hold_id: str) -> EscrowHold`
  Atomically moves `amount` from `payer.escrowed` back to `payer.available` and
  transitions `status` from `"HELD"` to `"REFUNDED"`. Raises `EscrowError` if
  `hold_id` does not exist or is not `"HELD"`.

## Concurrency Invariants

1. Zero deadlocks under arbitrary multi-threaded contention (32+ threads).
2. Zero lost updates on concurrent deposits, transfers, and escrow operations.
3. Strict total-balance conservation: `total_system_balance()` always equals
   `sum(initial_balances) + sum(successful_deposits)`.
4. Linearizable escrow terminal transitions: concurrent `release_escrow(h)` and
   `refund_escrow(h)` allow strictly one winner; the loser raises `EscrowError`.
