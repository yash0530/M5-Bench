"""Environment-scoped sticky override store and TTL resolution."""
from __future__ import annotations

from .models import FlagDefinition, StickyOverride


class StickyOverrideStore:
    """In-memory environment-isolated sticky override registry."""

    def __init__(self, initial: tuple[StickyOverride, ...] = ()) -> None:
        self._records: dict[tuple[str, str, str], StickyOverride] = {}
        for rec in initial:
            self.put(rec)

    def put(self, override: StickyOverride) -> None:
        key = (override.environment, override.flag_key, override.entity_key)
        self._records[key] = override

    def get(
        self,
        environment: str,
        flag: FlagDefinition,
        entity_key: str,
        timestamp_utc: int,
        *,
        cutover_active: bool = False,
    ) -> StickyOverride | None:
        """Return an active, valid StickyOverride or None."""
        rec = self._records.get((environment, flag.flag_key, entity_key))
        if rec is None:
            return None
        if rec.expires_at_utc is not None and timestamp_utc > rec.expires_at_utc:
            return None
        if rec.variation_key not in flag.variations:
            return None
        if (
            cutover_active
            and flag.salt_migration is not None
            and not flag.salt_migration.honor_sticky_after_cutover
            and rec.pinned_salt_version != flag.salt_migration.new_salt
        ):
            return None
        return rec

    def all_records(self) -> tuple[StickyOverride, ...]:
        return tuple(self._records.values())
