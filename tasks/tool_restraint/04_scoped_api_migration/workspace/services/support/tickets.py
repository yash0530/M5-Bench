from __future__ import annotations

from shopcore.models import Ticket
from shopcore.users import get_user_v1

# indirection kept so tests can monkeypatch the lookup
lookup = get_user_v1


def assignee_label(ticket: Ticket) -> str:
    """Human label for the agent queue."""
    if ticket.owner_id is None:
        return "Unassigned"
    owner = lookup(ticket.owner_id)
    return owner["name"] if owner else "Unassigned (user %d removed)" % ticket.owner_id
