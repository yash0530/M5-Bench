"""AcmeCRM SDK client (vendored 4.2.1; offline stub transport)."""
from __future__ import annotations


class CRMClient:
    def __init__(self, contacts=None):
        self._contacts = dict(contacts or {})
        self.updates = []

    def get_user_v1(self, crm_id: str) -> dict:
        """GET /api/v1/users/{crm_id} on AcmeCRM."""
        return dict(self._contacts.get(crm_id, {}))

    def update_email(self, crm_id: str, email: str) -> None:
        self._contacts.setdefault(crm_id, {})["email"] = email
        self.updates.append((crm_id, email))
