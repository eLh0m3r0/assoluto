"""Delete signups that nobody ever confirmed, together with their portals.

Bots register with addresses that often belong to strangers. Nobody clicks
the verification link, yet the address, the name and an empty portal stay
in the database. :func:`purge_unverified_signups` removes them completely.

It only takes what was never used. One sign of life (a confirmed e-mail, a
sign-in, a client, an order, a second user, a Stripe id, an invoice) and the
signup is left alone and reported as skipped. Used by
``scripts/purge_unverified_signups.py``; nothing runs it on a schedule.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.config import get_settings
from app.logging import get_logger

log = get_logger("app.platform.signup_cleanup")

#: The link works for 24 hours; the rest is for people who ask for a new one.
MIN_AGE = timedelta(days=14)


class CleanupRefused(Exception):
    """The set to delete is not the one the operator confirmed."""


@dataclass(frozen=True)
class Signup:
    identity_id: object
    email_domain: str
    created_at: datetime
    tenant_ids: tuple = ()
    slugs: tuple[str, ...] = ()


@dataclass
class CleanupResult:
    deleted: bool
    signups: list[Signup] = field(default_factory=list)
    skipped: list[Signup] = field(default_factory=list)


_IDENTITIES = text(
    "SELECT id, lower(email) AS email, created_at FROM platform_identities "
    "WHERE email_verified_at IS NULL AND last_login_at IS NULL "
    "  AND NOT is_platform_admin "
    "  AND created_at >= :since AND created_at < :before "
    "ORDER BY created_at FOR UPDATE"
)

# The billing address finds portals the retention job has emptied already:
# it deletes the membership but keeps the tenant row.
_TENANTS = text(
    "SELECT t.id, t.slug, ("
    "  t.stripe_customer_id IS NULL AND t.slug <> :demo "
    # Made by the same form, not by an operator for somebody whose address a
    # bot had used before.
    "  AND t.created_at BETWEEN CAST(:created AS timestamptz) - interval '1 hour' "
    "    AND CAST(:created AS timestamptz) + interval '1 hour' "
    "  AND NOT EXISTS (SELECT 1 FROM platform_subscriptions s WHERE s.tenant_id = t.id "
    "    AND (s.status NOT IN ('trialing', 'canceled') OR s.stripe_customer_id IS NOT NULL "
    "         OR s.stripe_subscription_id IS NOT NULL OR s.continue_requested_at IS NOT NULL "
    "         OR s.agreed_price_cents IS NOT NULL)) "
    "  AND NOT EXISTS (SELECT 1 FROM platform_invoices x WHERE x.tenant_id = t.id) "
    "  AND NOT EXISTS (SELECT 1 FROM users u WHERE u.tenant_id = t.id "
    "    AND (lower(u.email) <> :email OR u.last_login_at IS NOT NULL)) "
    "  AND NOT EXISTS (SELECT 1 FROM platform_tenant_memberships m WHERE m.tenant_id = t.id "
    "    AND m.identity_id <> :identity) "
    "  AND NOT EXISTS (SELECT 1 FROM customers x WHERE x.tenant_id = t.id) "
    "  AND NOT EXISTS (SELECT 1 FROM orders x WHERE x.tenant_id = t.id) "
    "  AND NOT EXISTS (SELECT 1 FROM products x WHERE x.tenant_id = t.id) "
    "  AND NOT EXISTS (SELECT 1 FROM assets x WHERE x.tenant_id = t.id) "
    ") AS untouched "
    "FROM tenants t WHERE lower(t.billing_email) = :email "
    "   OR t.id IN (SELECT tenant_id FROM platform_tenant_memberships WHERE identity_id = :identity) "
    "ORDER BY t.slug FOR UPDATE OF t"
)


async def _collect(
    conn: AsyncConnection, since: datetime, before: datetime
) -> tuple[list[Signup], list[Signup]]:
    demo = get_settings().public_demo_tenant or ""
    signups: list[Signup] = []
    skipped: list[Signup] = []
    for identity in (await conn.execute(_IDENTITIES, {"since": since, "before": before})).all():
        tenants = (
            await conn.execute(
                _TENANTS,
                {
                    "email": identity.email,
                    "identity": identity.id,
                    "created": identity.created_at,
                    "demo": demo,
                },
            )
        ).all()
        signup = Signup(
            identity_id=identity.id,
            email_domain=identity.email.rsplit("@", 1)[-1],
            created_at=identity.created_at,
            tenant_ids=tuple(t.id for t in tenants),
            slugs=tuple(t.slug for t in tenants),
        )
        (signups if all(t.untouched for t in tenants) else skipped).append(signup)
    return signups, skipped


async def purge_unverified_signups(
    engine: AsyncEngine,
    *,
    since: date,
    confirm: int | None = None,
    now: datetime | None = None,
) -> CleanupResult:
    """List (``confirm=None``) or delete the unverified signups since ``since``.

    ``confirm`` is the number of signups the operator saw in the dry run.
    Another number means the set has changed: nothing is deleted.
    """
    current = now or datetime.now(UTC)
    start = datetime.combine(since, time.min, tzinfo=UTC)
    async with engine.begin() as conn:
        signups, skipped = await _collect(conn, start, current - MIN_AGE)
        if confirm is None:
            return CleanupResult(False, signups, skipped)
        if confirm != len(signups):
            raise CleanupRefused(f"{len(signups)} signups match now, not {confirm}")
        tenant_ids = [tid for s in signups for tid in s.tenant_ids]
        # Everything else of an unused portal goes with it (ON DELETE CASCADE).
        for table, ids in (
            ("tenants", tenant_ids),
            ("platform_identities", [s.identity_id for s in signups]),
        ):
            if ids:
                await conn.execute(
                    text(f"DELETE FROM {table} WHERE id IN :ids").bindparams(
                        bindparam("ids", expanding=True)
                    ),
                    {"ids": ids},
                )
    log.info("signup_cleanup.deleted", signups=len(signups), tenants=len(tenant_ids))
    return CleanupResult(True, signups, skipped)
