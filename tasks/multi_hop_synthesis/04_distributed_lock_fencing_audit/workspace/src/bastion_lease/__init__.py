"""BastionLease distributed lease & monotonic fencing-token verification engine."""
from __future__ import annotations

from .audit import audit_wal_history
from .client import execute_guarded_batch, execute_guarded_write
from .clock import can_holder_write, can_renew_lease, is_lease_reclaimable
from .errors import (
    BastionError,
    CasConflictError,
    ClientLeaseUnsafeError,
    InvalidLeaseRequestError,
    InvalidStorageOpError,
    LeaseExpiredError,
    LeaseNotFoundError,
    LeaseOwnershipError,
    RecoveryCorruptionError,
    StaleTokenError,
)
from .lease_manager import LeaseManager
from .loader import load_cluster_bounds, load_fencing_scenarios
from .models import (
    BatchWriteOp,
    ClusterBounds,
    Lease,
    SplitBrainAuditReport,
    StoredValue,
    WALRecord,
    WALRecordType,
)
from .recovery import RecoveredCluster, recover_cluster, recover_coordinator, recover_storage
from .storage import FencedStorageEngine
from .telemetry import ClusterTelemetrySnapshot, compute_storage_state_digest
from .wal import WriteAheadLog

__all__ = [
    "BastionError",
    "BatchWriteOp",
    "CasConflictError",
    "ClientLeaseUnsafeError",
    "ClusterBounds",
    "ClusterTelemetrySnapshot",
    "FencedStorageEngine",
    "InvalidLeaseRequestError",
    "InvalidStorageOpError",
    "Lease",
    "LeaseExpiredError",
    "LeaseManager",
    "LeaseNotFoundError",
    "LeaseOwnershipError",
    "RecoveredCluster",
    "RecoveryCorruptionError",
    "SplitBrainAuditReport",
    "StaleTokenError",
    "StoredValue",
    "WALRecord",
    "WALRecordType",
    "WriteAheadLog",
    "audit_wal_history",
    "can_holder_write",
    "can_renew_lease",
    "compute_storage_state_digest",
    "execute_guarded_batch",
    "execute_guarded_write",
    "is_lease_reclaimable",
    "load_cluster_bounds",
    "load_fencing_scenarios",
    "recover_cluster",
    "recover_coordinator",
    "recover_storage",
]
