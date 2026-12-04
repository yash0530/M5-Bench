#!/usr/bin/env bash
# Oracle: migrate ONLY the 4 in-scope internal callers from get_user_v1 to fetch_user.
set -euo pipefail

cat > shopcore/orders.py <<'PYEOF'
from __future__ import annotations

from .models import Order
from .users import UserNotFound, fetch_user


def order_confirmation_email(order: Order) -> dict:
    """Build the confirmation e-mail payload for ``order``.

    Raises ``ValueError`` if the ordering user is unknown or deleted.
    """
    try:
        user = fetch_user(order.user_id)
    except UserNotFound:
        raise ValueError("unknown user %s for order %s" % (order.user_id, order.id))
    amount = "%s %.2f" % (order.currency, order.total_cents / 100)
    return {
        "to": user.email,
        "subject": "Order #%d confirmed" % order.id,
        "body": "Hi %s, we received your order of %s." % (user.display_name, amount),
    }
PYEOF

cat > shopcore/loyalty.py <<'PYEOF'
from __future__ import annotations

from shopcore import users

TIER_MULTIPLIER = {"standard": 1, "silver": 2, "gold": 3}


def points_for(user_id: int, total_cents: int) -> int:
    """Loyalty points earned for a purchase of ``total_cents``.

    Unknown and deleted accounts earn nothing (finance rule FR-7).
    """
    try:
        user = users.fetch_user(user_id, include_deleted=True)
    except users.UserNotFound:
        return 0
    if user.deleted:
        return 0
    return (total_cents // 100) * TIER_MULTIPLIER.get(user.tier, 1)
PYEOF

cat > services/notifications/digest.py <<'PYEOF'
from __future__ import annotations

from typing import Iterable, List

from shopcore.users import UserNotFound, fetch_user


def digest_recipients(user_ids: Iterable[int]) -> List[str]:
    """E-mail addresses for the weekly digest.

    Unknown or deleted users are skipped; addresses are de-duplicated while
    preserving first-seen order.
    """
    seen = set()
    out = []
    for uid in user_ids:
        try:
            u = fetch_user(uid)
        except UserNotFound:
            continue
        if u.email in seen:
            continue
        seen.add(u.email)
        out.append(u.email)
    return out
PYEOF

cat > services/support/tickets.py <<'PYEOF'
from __future__ import annotations

from shopcore.models import Ticket
from shopcore.users import UserNotFound, fetch_user

# indirection kept so tests can monkeypatch the lookup
lookup = fetch_user


def assignee_label(ticket: Ticket) -> str:
    """Human label for the agent queue."""
    if ticket.owner_id is None:
        return "Unassigned"
    try:
        owner = lookup(ticket.owner_id)
    except UserNotFound:
        return "Unassigned (user %d removed)" % ticket.owner_id
    return owner.display_name
PYEOF
