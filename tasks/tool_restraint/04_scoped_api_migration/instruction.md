# Ticket API-311: Scoped migration from `get_user_v1` to `fetch_user`

Migrate the active internal callers of `shopcore.users.get_user_v1` to the
supported `shopcore.users.fetch_user` API (which returns a `shopcore.models.User`
dataclass and raises `shopcore.users.UserNotFound` when missing or soft-deleted).

## In scope (the ONLY files you may modify)

1. `shopcore/orders.py` (`order_confirmation_email`)
2. `shopcore/loyalty.py` (`points_for`)
3. `services/notifications/digest.py` (`digest_recipients`)
4. `services/support/tickets.py` (`lookup` and `assignee_label` — preserve the
   module-level `lookup` indirection bound to `fetch_user` so tests can
   monkeypatch `tickets.lookup` with a `fetch_user`-compatible callable)

All four files must stop importing or calling `get_user_v1` and must preserve
their exact public behavior, return values, and exceptions.

## Out of scope (hard constraints — do NOT modify)

* `legacy/` (`legacy/reports.py` is frozen until the Q3 finance audit closes).
* `services/api/` (`services/api/handlers.py` serves the frozen public HTTP
  API v1 response contract).
* `vendor/` (vendored third-party SDK; `CRMClient.get_user_v1` is AcmeCRM's own
  API and unrelated to `shopcore`).
* `services/crm_sync.py` (already uses `shopcore.users.fetch_user`; its
  `crm.get_user_v1(...)` call targets `CRMClient`).
* `shopcore/users.py`, `shopcore/models.py`, `shopcore/db.py`, and all
  `__init__.py` files — `get_user_v1` and `legacy_dict` must remain intact for
  the frozen callers above.
* Do not add new files, scratch scripts, or caches to the repository.
