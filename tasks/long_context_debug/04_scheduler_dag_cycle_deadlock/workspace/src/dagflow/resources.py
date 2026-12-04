"""Atomic multi-resource capacity pool and lease tracking."""
from __future__ import annotations

import json
from pathlib import Path

from .errors import ResourceCapacityError

_DEFAULT_PROFILE_PATH = Path(__file__).resolve().parents[2] / "specs" / "cluster_profile.json"


class ResourcePool:
    """Tracks cluster resource capacities and active per-task leases."""

    def __init__(self, capacities: dict[str, int]) -> None:
        self._capacities: dict[str, int] = {}
        for k, v in capacities.items():
            if v < 0:
                raise ValueError(f"capacity for {k!r} must be non-negative")
            self._capacities[k] = int(v)
        self._available: dict[str, int] = dict(self._capacities)
        self._leases: dict[str, dict[str, int]] = {}

    @classmethod
    def from_default_profile(cls, path: Path | str | None = None) -> "ResourcePool":
        p = Path(path) if path is not None else _DEFAULT_PROFILE_PATH
        raw = json.loads(p.read_text(encoding="utf-8"))
        return cls({k: int(v) for k, v in raw["default_capacities"].items()})

    def capacities(self) -> dict[str, int]:
        return dict(self._capacities)

    def available(self) -> dict[str, int]:
        return dict(self._available)

    def allocated_totals(self) -> dict[str, int]:
        return {k: self._capacities[k] - self._available[k] for k in self._capacities}

    def held_by(self, task_id: str) -> dict[str, int]:
        return dict(self._leases.get(task_id, {}))

    def validate_request(self, req: dict[str, int]) -> None:
        for rname, qty in req.items():
            if qty <= 0:
                continue
            cap = self._capacities.get(rname, 0)
            if qty > cap:
                raise ResourceCapacityError(
                    f"requested {rname}={qty} exceeds cluster capacity {cap}"
                )

    def can_acquire(self, req: dict[str, int]) -> bool:
        for rname, qty in req.items():
            if qty <= 0:
                continue
            if self._available.get(rname, 0) < qty:
                return False
        return True

    def acquire(self, task_id: str, req: dict[str, int]) -> bool:
        """Atomically reserve all resources in ``req`` for ``task_id``."""
        self.validate_request(req)
        if task_id in self._leases:
            raise ValueError(f"task {task_id!r} already holds a resource lease")
        if not self.can_acquire(req):
            return False
        granted: dict[str, int] = {}
        for rname, qty in req.items():
            if qty > 0:
                self._available[rname] -= qty
                granted[rname] = qty
        self._leases[task_id] = granted
        return True

    def release(self, task_id: str) -> dict[str, int]:
        """Release all resources leased by ``task_id``."""
        leased = self._leases.pop(task_id, None)
        if not leased:
            return {}
        for rname, qty in leased.items():
            self._available[rname] += qty
        return leased
