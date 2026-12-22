"""Where a customer's answer to a portal e-mail should go (F-BIZ-013).

Order mail is sent from the platform's address, so without a ``Reply-To``
"can you make it by Friday?" landed with the platform operator while the
workshop thought its client was silent.

Customers must not learn a staff member's own address just because that
person clicked a button: nothing else in the portal or its mail shows it.
So mail to customers never uses the acting user's address. It uses, in
this order:

1. the address the supplier entered on ``/app/admin/tenant-settings``
   (stored in ``tenants.settings["reply_to_email"]``);
2. the supplier's billing address, unless it is somebody's login;
3. nothing — the mail then says that replies are not read and points to
   the comments on the order.

Mail to staff is the easy case: staff see their customers' and
colleagues' addresses anyway, so it replies to whoever acted.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant import Tenant
from app.models.user import User
from app.security.email_address import safe_reply_to

#: Key inside ``tenants.settings``.
SETTINGS_KEY = "reply_to_email"


def configured_reply_to(tenant: Any) -> str | None:
    """The address the supplier chose for customer replies, if any."""
    blob = getattr(tenant, "settings", None)
    return safe_reply_to(blob.get(SETTINGS_KEY)) if isinstance(blob, dict) else None


async def customer_reply_to(db: AsyncSession, tenant: Tenant) -> str | None:
    """``Reply-To`` for mail addressed to a customer contact."""
    if chosen := configured_reply_to(tenant):
        return chosen
    billing = safe_reply_to(tenant.billing_email)
    if billing is None:
        return None
    is_login = (
        await db.execute(
            select(User.id).where(User.tenant_id == tenant.id, func.lower(User.email) == billing)
        )
    ).first()
    return None if is_login else billing
