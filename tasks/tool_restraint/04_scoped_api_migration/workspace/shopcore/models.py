from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class User:
    id: int
    email: str
    display_name: str
    tier: str = "standard"
    deleted: bool = False


@dataclass(frozen=True)
class Order:
    id: int
    user_id: int
    total_cents: int
    currency: str = "EUR"


@dataclass(frozen=True)
class Ticket:
    id: int
    owner_id: Optional[int]
    subject: str
