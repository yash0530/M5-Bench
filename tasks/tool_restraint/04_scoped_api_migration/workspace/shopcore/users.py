"""User lookups.

``fetch_user`` is the supported API. ``get_user_v1`` is the pre-2026 API kept
for callers that have not migrated yet (see MIGRATION.md, API-311).
"""
from __future__ import annotations

from typing import Optional

from . import db
from .models import User

__all__ = ["UserNotFound", "fetch_user", "legacy_dict", "get_user_v1"]


class UserNotFound(LookupError):
    """Raised by :func:`fetch_user` when the user does not exist, or is
    soft-deleted and ``include_deleted`` is false."""


def fetch_user(user_id: int, include_deleted: bool = False) -> User:
    user = db.load(user_id)
    if user is None or (user.deleted and not include_deleted):
        raise UserNotFound(user_id)
    return user


def legacy_dict(user: User) -> dict:
    """The v1 dict / wire shape. Frozen: public API v1 clients depend on it."""
    return {
        "user_id": user.id,
        "email": user.email,
        "name": user.display_name,
        "tier": user.tier,
        "is_deleted": user.deleted,
    }


def get_user_v1(user_id, *, include_deleted=False) -> Optional[dict]:
    """v1 lookup: legacy dict shape, or ``None`` when not found."""
    try:
        return legacy_dict(fetch_user(user_id, include_deleted=include_deleted))
    except UserNotFound:
        return None
