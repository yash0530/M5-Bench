from __future__ import annotations

from typing import Iterable, List

from shopcore.users import get_user_v1 as load_user


def digest_recipients(user_ids: Iterable[int]) -> List[str]:
    """E-mail addresses for the weekly digest.

    Unknown or deleted users are skipped; addresses are de-duplicated while
    preserving first-seen order.
    """
    seen = set()
    out = []
    for uid in user_ids:
        u = load_user(uid)
        if u is None:
            continue
        if u["email"] in seen:
            continue
        seen.add(u["email"])
        out.append(u["email"])
    return out
