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
        # BUG: omits environment from storage key, leaking overrides across dev/staging/prod!
        key = ("*", override.flag_key, override.entity_key)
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
        rec = self._records.get(("*", flag.flag_key, entity_key))
        if rec is None:
            return None
        # BUG: strict `<` misses exact TTL boundary `timestamp_utc == expires_at_utc`.
        if rec.expires_at_utc is not None and not (timestamp_utc < rec.expires_at_utc):
            return None
        # BUG: fails to check whether rec.variation_key still exists in flag.variations,
        # and fails to honor salt_migration.honor_sticky_after_cutover!
        return rec

    def all_records(self) -> tuple[StickyOverride, ...]:
        return tuple(self._records.values())
