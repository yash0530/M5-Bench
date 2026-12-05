"""Grader for multi_hop_synthesis/04_distributed_lock_fencing_audit."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _m5grade as g  # noqa: E402

CFG = g.BugfixConfig(
    protected=(
        "pyproject.toml",
        "README.md",
        "docs/",
        "specs/",
        "src/bastion_lease/models.py",
        "src/bastion_lease/wal.py",
        "src/bastion_lease/audit.py",
        "src/bastion_lease/telemetry.py",
        "src/bastion_lease/client.py",
        "src/bastion_lease/simulator.py",
        "src/bastion_lease/cluster_verifier.py",
        "src/bastion_lease/replication.py",
        "src/bastion_lease/deadlock_audit.py",
        "tests/test_smoke_clock.py",
        "tests/test_smoke_leases.py",
        "tests/test_smoke_storage.py",
        "tests/test_smoke_recovery.py",
    )
)

if __name__ == "__main__":
    g.main(lambda ctx, rep: g.grade_bugfix_reverse(ctx, rep, CFG), reverse_required=True)