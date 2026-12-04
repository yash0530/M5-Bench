"""Push e-mail changes from shopcore to AcmeCRM (already on fetch_user)."""
from __future__ import annotations

from shopcore.users import UserNotFound, fetch_user
from vendor.acmecrm.client import CRMClient


def sync_contact(crm: CRMClient, user_id: int, crm_id: str) -> bool:
    """Returns True if an update was sent to the CRM."""
    try:
        user = fetch_user(user_id)
    except UserNotFound:
        return False
    # AcmeCRM SDK's own "v1" contact endpoint — unrelated to shopcore's API.
    contact = crm.get_user_v1(crm_id)
    if contact.get("email") == user.email:
        return False
    crm.update_email(crm_id, user.email)
    return True
