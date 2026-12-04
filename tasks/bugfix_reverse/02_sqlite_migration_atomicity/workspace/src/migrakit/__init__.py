"""migrakit: minimal, dependency-free SQLite schema migrations."""
from .discovery import NO_TRANSACTION_PRAGMA, DiscoveryError, Migration, discover
from .runner import AppliedMigration, ChecksumMismatch, MigrationError, applied, migrate, status

__all__ = [
    "AppliedMigration", "ChecksumMismatch", "DiscoveryError", "Migration", "MigrationError",
    "NO_TRANSACTION_PRAGMA", "applied", "discover", "migrate", "status",
]
__version__ = "0.6.1"
