# Linearizability & Split-Brain Safety Proof Notes

This reference documents the formal safety invariants relating `clock.py`, `lease_manager.py`, `storage.py`, `recovery.py`, and `audit.py`.

## 1. Skew-Cooldown Disjointness Theorem

Assume every node's local clock $C_i(t)$ stays within $\Delta = \text{max\_clock\_skew\_ms}$ of true physical time $t$:
$$|C_i(t) - t| \le \Delta$$
and coordinator cooldown satisfies $\Gamma = \text{reacquire\_cooldown\_ms} \ge 2\Delta$.

Suppose Owner $A$ holds lease $L_1$ with coordinator expiration $E_1$ (`expires_at_ms`), and Owner $B$ later acquires $L_2$ after expiration at coordinator time $t_{\text{grant}}$:
1. By `can_holder_write`: Owner $A$ only emits writes while $C_A(t) + \Delta < E_1$. Since $t - \Delta \le C_A(t)$, any write emitted by $A$ satisfies $t < E_1$ in true time (and coordinator clock $C_{\text{coord}}(t) \le t + \Delta < E_1 + \Delta$)!
2. By `is_lease_reclaimable`: Coordinator only grants $L_2$ when $C_{\text{coord}}(t_{\text{grant}}) \ge E_1 + \Gamma \ge E_1 + 2\Delta$.
3. Therefore, in true time, $t_{\text{grant}} \ge C_{\text{coord}}(t_{\text{grant}}) - \Delta \ge E_1 + \Delta$, strictly after the latest possible write emission of Owner $A$ ($t < E_1$)!
4. Even if Owner $A$'s write packet is **arbitrarily delayed in the network** and arrives *after* $t_{\text{grant}}$, once Owner $B$ advances `storage.advance_barrier(lock_key, token=2)` or commits any write with `token=2`, `high_watermark_token[lock_key]` becomes `2` and rejects `token=1` permanently with `StaleTokenError`.

## 2. Why Per-Key Watermarks Fail Under Multi-Key Locks

Suppose lock `L` protects a composite shard (`key_a`, `key_b`, `key_c`):
- Owner $A$ (`token=1`) writes `key_a = "v1"`.
- Owner $A$ pauses (GC/network partition), lease expires, cooldown elapses, Owner $B$ (`token=2`) acquires `L` and updates `key_b = "v2"` (and has not yet touched `key_a` or `key_c`).
- Owner $A$'s stale packet (`token=1`) arrives targeting `key_c = "corrupt"`.
- If storage only tracked `cur.last_token` per `(lock_key, key)`, `key_c` has no prior entry (`cur is None`), so `token=1` would **succeed**, corrupting `key_c` under `L`!
- Tracking `high_watermark_token[lock_key]` ensures `1 < hwm[L] (2)` rejects Owner $A$'s write to `key_c` immediately.

## 3. Atomic Multi-Key Batch Invariant

In `fenced_batch_write(lock_key, ops, token)`:
- Suppose `ops = [PUT("k1", 10), CAS("k2", expected_version=99, value=20)]` where `"k2"` currently has `version=1`.
- If `"k1"` is mutated before checking `"k2"`, the raised `CasConflictError` leaves `"k1"` dirty (`partial commit`)!
- Therefore `fenced_batch_write` MUST stage all reads/writes against a temporary `staged` map, validate every `CAS` and `op_type`, and mutate `self._data` and `self._high_watermark` ONLY after every op in `ops` passes validation.

## 4. Crash-Recovery Monotonicity Induction

Let $M_k$ be `max_issued_token[lock_key]` across the entire prefix of WAL records `1 .. k`.
- Initially $M_0 = 0$.
- Every `GRANT` picks `token = M_{k-1} + 1 > M_{k-1}`.
- `RENEW` preserves `cur.fencing_token` ($= M_{k-1}$).
- `RELEASE` and `EXPIRE` clear `_active_leases[lock_key]` while leaving $M_k = M_{k-1}$ unchanged.
- On coordinator crash and recovery from WAL, replaying all records reconstructs $M_n$ from **all** `GRANT`/`RENEW`/`RELEASE`/`EXPIRE` records (not just active leases!), ensuring the first post-crash `GRANT` emits $M_n + 1$ even if the lock was released right before the crash!
