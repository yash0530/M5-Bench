"""Locate and load migration files.

Layout: ``<dir>/<version>_<name>.sql`` where ``version`` is a positive integer
(zero padding optional) and ``name`` is ``[a-z0-9_]+``. Migrations are applied
in ascending numeric version order.

A migration whose first non-blank line is exactly ``-- migrakit:no-transaction``
is executed outside of a transaction (needed for statements such as ``VACUUM``
that SQLite refuses to run inside one). Every other migration is applied
atomically: either all of its statements and its ledger row are committed, or
none are.

Migration files must not contain transaction control statements
(``BEGIN``/``COMMIT``/``ROLLBACK``/``SAVEPOINT``) of their own.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

NO_TRANSACTION_PRAGMA = "-- migrakit:no-transaction"
_FILENAME = re.compile(r"^(?P<version>\d+)_(?P<name>[a-z0-9_]+)\.sql$")


class DiscoveryError(ValueError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    path: Path
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()

    @property
    def transactional(self) -> bool:
        for line in self.sql.splitlines():
            if line.strip():
                return line.strip() != NO_TRANSACTION_PRAGMA
        return True


def discover(directory: str | Path) -> list[Migration]:
    directory = Path(directory)
    if not directory.is_dir():
        raise DiscoveryError(f"migration directory not found: {directory}")
    found: dict[int, Migration] = {}
    for path in directory.iterdir():
        if path.suffix != ".sql":
            continue
        m = _FILENAME.match(path.name)
        if not m:
            raise DiscoveryError(f"bad migration filename: {path.name}")
        version = int(m["version"])
        if version <= 0:
            raise DiscoveryError(f"migration versions start at 1: {path.name}")
        if version in found:
            raise DiscoveryError(f"duplicate migration version {version}: {found[version].path.name}, {path.name}")
        found[version] = Migration(version, m["name"], path, path.read_text(encoding="utf-8"))
    return [found[v] for v in sorted(found)]
