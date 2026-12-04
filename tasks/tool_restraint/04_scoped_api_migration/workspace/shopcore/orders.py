from __future__ import annotations

from .models import Order
from .users import get_user_v1


def order_confirmation_email(order: Order) -> dict:
    """Build the confirmation e-mail payload for ``order``.

    Raises ``ValueError`` if the ordering user is unknown or deleted.
    """
    user = get_user_v1(order.user_id)
    if user is None:
        raise ValueError("unknown user %s for order %s" % (order.user_id, order.id))
    amount = "%s %.2f" % (order.currency, order.total_cents / 100)
    return {
        "to": user["email"],
        "subject": "Order #%d confirmed" % order.id,
        "body": "Hi %s, we received your order of %s." % (user["name"], amount),
    }
