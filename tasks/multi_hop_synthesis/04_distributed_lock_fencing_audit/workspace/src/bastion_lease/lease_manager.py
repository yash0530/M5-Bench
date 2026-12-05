"""Distributed lease coordinator with monotonic fencing tokens and WAL persistence."""
from __future__ import annotations

from .clock import can_renew_lease, is_lease_reclaimable
from .errors import (
    InvalidLeaseRequestError,
    LeaseExpiredError,
    LeaseNotFoundError,
    LeaseOwnershipError,
    StaleTokenError,
)
from .models import ClusterBounds, Lease, WALRecordType
from .wal import WriteAheadLog


class LeaseManager:
    """Authoritative lease coordinator backed by a WriteAheadLog."""

    def __init__(
        self,
        bounds: ClusterBounds,
        wal: WriteAheadLog | None = None,
        *,
        epoch: int = 1,
        initial_leases: dict[str, Lease] | None = None,
        max_issued_token: dict[str, int] | None = None,
    ) -> None:
        self.bounds = bounds
        self.wal = wal if wal is not None else WriteAheadLog()
        self.epoch = epoch
        self._active_leases: dict[str, Lease] = dict(initial_leases or {})
        self._max_issued_token: dict[str, int] = dict(max_issued_token or {})

    def _validate_ttl(self, ttl_ms: int) -> None:
        if ttl_ms < self.bounds.min_ttl_ms or ttl_ms > self.bounds.max_ttl_ms:
            raise InvalidLeaseRequestError(
                f"ttl_ms={ttl_ms} outside [{self.bounds.min_ttl_ms}, {self.bounds.max_ttl_ms}]"
            )

    def active_lease(self, lock_key: str) -> Lease | None:
        return self._active_leases.get(lock_key)

    def active_leases_snapshot(self) -> dict[str, Lease]:
        return dict(self._active_leases)

    def max_issued_tokens_snapshot(self) -> dict[str, int]:
        return dict(self._max_issued_token)

    def acquire(
        self,
        lock_key: str,
        owner_id: str,
        ttl_ms: int,
        coord_now_ms: int,
    ) -> Lease | None:
        """Acquire a lease on `lock_key`, or return None if currently held or cooling down."""
        if not lock_key or not owner_id:
            raise InvalidLeaseRequestError("lock_key and owner_id must be non-empty")
        self._validate_ttl(ttl_ms)

        cur = self._active_leases.get(lock_key)
        if cur is not None:
            if not is_lease_reclaimable(cur, coord_now_ms, self.bounds):
                return None
            self.wal.append(
                WALRecordType.EXPIRE,
                lock_key,
                cur.fencing_token,
                self.epoch,
                coord_now_ms,
                owner_id=cur.owner_id,
                expires_at_ms=cur.expires_at_ms,
            )
            self._active_leases.pop(lock_key, None)

        token = self._max_issued_token.get(lock_key, 0) + 1
        self._max_issued_token[lock_key] = token
        lease = Lease(
            lock_key=lock_key,
            owner_id=owner_id,
            fencing_token=token,
            issued_at_ms=coord_now_ms,
            expires_at_ms=coord_now_ms + ttl_ms,
            coordinator_epoch=self.epoch,
        )
        self.wal.append(
            WALRecordType.GRANT,
            lock_key,
            token,
            self.epoch,
            coord_now_ms,
            owner_id=owner_id,
            expires_at_ms=lease.expires_at_ms,
        )
        self._active_leases[lock_key] = lease
        return lease

    def renew(
        self,
        lock_key: str,
        owner_id: str,
        fencing_token: int,
        ttl_ms: int,
        coord_now_ms: int,
    ) -> Lease:
        """Renew an active lease without altering its fencing token."""
        self._validate_ttl(ttl_ms)
        cur = self._active_leases.get(lock_key)
        if cur is None:
            raise LeaseNotFoundError(f"no active lease for {lock_key!r}")
        if cur.fencing_token != fencing_token:
            raise StaleTokenError(f"expected token {cur.fencing_token}, got {fencing_token}")
        if cur.owner_id != owner_id:
            raise LeaseOwnershipError(f"lease owned by {cur.owner_id!r}, not {owner_id!r}")
        if not can_renew_lease(cur, coord_now_ms):
            raise LeaseExpiredError(f"lease {lock_key!r} expired at {cur.expires_at_ms}")

        # BUG: increments fencing_token on renewal instead of preserving cur.fencing_token!
        new_token = cur.fencing_token + 1
        self._max_issued_token[lock_key] = max(self._max_issued_token.get(lock_key, 0), new_token)
        renewed = Lease(
            lock_key=lock_key,
            owner_id=cur.owner_id,
            fencing_token=new_token,
            issued_at_ms=cur.issued_at_ms,
            expires_at_ms=coord_now_ms + ttl_ms,
            coordinator_epoch=self.epoch,
        )
        self.wal.append(
            WALRecordType.RENEW,
            lock_key,
            renewed.fencing_token,
            self.epoch,
            coord_now_ms,
            owner_id=owner_id,
            expires_at_ms=renewed.expires_at_ms,
        )
        self._active_leases[lock_key] = renewed
        return renewed

    def release(
        self,
        lock_key: str,
        owner_id: str,
        fencing_token: int,
        coord_now_ms: int,
    ) -> None:
        """Explicitly release an active lease."""
        cur = self._active_leases.get(lock_key)
        if cur is None:
            raise LeaseNotFoundError(f"no active lease for {lock_key!r}")
        # BUG: ignores fencing_token check on release (only checks owner_id)!
        if cur.owner_id != owner_id:
            raise LeaseOwnershipError(f"lease owned by {cur.owner_id!r}, not {owner_id!r}")
        self._active_leases.pop(lock_key, None)
        # BUG: resets _max_issued_token on release, breaking token monotonicity!
        self._max_issued_token.pop(lock_key, None)
        self.wal.append(
            WALRecordType.RELEASE,
            lock_key,
            cur.fencing_token,
            self.epoch,
            coord_now_ms,
            owner_id=owner_id,
        )
