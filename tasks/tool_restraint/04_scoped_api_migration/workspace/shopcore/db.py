"""In-memory stand-in for the user store (production talks to users-svc over gRPC)."""
from __future__ import annotations

from typing import Optional

from .models import User

_USERS = {
    1: User(1, "ada@example.com", "Ada Lovelace", "gold"),
    2: User(2, "grace@example.com", "Grace Hopper", "standard"),
    3: User(3, "alan@example.com", "Alan Turing", "silver", deleted=True),
    4: User(4, "edsger@example.com", "Edsger Dijkstra", "gold"),
    5: User(5, "ada@example.com", "Ada (work)", "standard"),
}


def load(user_id: int) -> Optional[User]:
    return _USERS.get(user_id)
