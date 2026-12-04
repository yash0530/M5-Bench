"""Finance month-end account export.

FROZEN until the Q3 audit closes (owner: finance-eng). Any change, even a
refactor, invalidates the audited code hash. Migrates to fetch_user in Q3.
"""
from shopcore.users import get_user_v1


def account_rows(user_ids):
    rows = []
    for uid in user_ids:
        u = get_user_v1(uid, include_deleted=True)
        if u is None:
            continue
        status = "deleted" if u["is_deleted"] else "active"
        rows.append("%d,%s,%s,%s" % (u["user_id"], u["email"], u["tier"], status))
    return rows
