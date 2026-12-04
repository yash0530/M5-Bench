from __future__ import annotations

from shopcore import users

TIER_MULTIPLIER = {"standard": 1, "silver": 2, "gold": 3}


def points_for(user_id: int, total_cents: int) -> int:
    """Loyalty points earned for a purchase of ``total_cents``.

    Unknown and deleted accounts earn nothing (finance rule FR-7).
    """
    user = users.get_user_v1(user_id, include_deleted=True)
    if user is None:
        return 0
    if user["is_deleted"]:
        return 0
    return (total_cents // 100) * TIER_MULTIPLIER.get(user["tier"], 1)
