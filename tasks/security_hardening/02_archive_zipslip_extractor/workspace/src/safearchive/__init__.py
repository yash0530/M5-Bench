"""safearchive: Hardened stdlib-only ZIP and TAR archive extractor."""

from .extractor import (
    ArchiveSecurityError,
    ExtractionPolicy,
    PathCollisionError,
    PathTraversalError,
    SymlinkEscapeError,
    ZipBombError,
    safe_extract,
)

__all__ = [
    "ArchiveSecurityError",
    "PathTraversalError",
    "SymlinkEscapeError",
    "ZipBombError",
    "PathCollisionError",
    "ExtractionPolicy",
    "safe_extract",
]
