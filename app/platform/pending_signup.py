"""Signup in two steps: the form asks, the link in the mail creates.

Sending the form stores a :class:`PendingSignup` and mails a link. Only the
person who can read that mailbox chooses the password, and only then do the
portal and the account exist. A bot that sends the form, however human it
looks, ends here; and nobody can set a password on an address that is not
theirs and wait for its owner to confirm it.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant import Tenant
from app.platform.models import Identity, PendingSignup
from app.platform.service import (
    DuplicateIdentityEmail,
    DuplicateTenantSlug,
    can_be_reclaimed,
    find_identity_by_email,
    signup_tenant,
)
from app.platform.validation import SignupForm

#: The mailed link works for a day. "Send again" makes a new one until the
#: daily job (``periodic.cleanup_abandoned_signups``) deletes the row.
LINK_MAX_AGE_SECONDS = 24 * 3600


@dataclass(frozen=True)
class SignupRequest:
    """A pending signup, detached: it survives a rollback of the session."""

    id: UUID
    email: str
    company_name: str
    slug: str
    plan: str
    ref: str
    ref_tenant: str


def _detached(row: PendingSignup) -> SignupRequest:
    return SignupRequest(
        id=row.id,
        email=row.email,
        company_name=row.company_name,
        slug=row.slug,
        plan=row.plan,
        ref=row.ref,
        ref_tenant=row.ref_tenant,
    )


async def request_signup(
    db: AsyncSession,
    form: SignupForm,
    *,
    plan: str,
    ref: str,
    ref_tenant: str,
) -> SignupRequest:
    """Store the form. Says early what would only fail after the mail.

    The subdomain is not reserved: otherwise bots could block names. The
    second step asks for another one if it was taken meanwhile.
    """
    if await _slug_taken(db, form.slug):
        raise DuplicateTenantSlug(form.slug)
    existing = await find_identity_by_email(db, form.owner_email)
    if existing is not None and not can_be_reclaimed(existing):
        raise DuplicateIdentityEmail(form.owner_email)
    row = PendingSignup(
        id=uuid4(),
        email=form.owner_email,
        company_name=form.company_name,
        slug=form.slug,
        plan=plan,
        ref=ref,
        ref_tenant=ref_tenant,
    )
    db.add(row)
    await db.flush()
    return _detached(row)


async def _slug_taken(db: AsyncSession, slug: str) -> bool:
    return (
        await db.execute(select(Tenant.id).where(Tenant.slug == slug))
    ).scalar_one_or_none() is not None


async def find_signup(
    db: AsyncSession, signup_id: UUID, *, lock: bool = False
) -> SignupRequest | None:
    """``lock`` makes a second click wait for the first, on this link or on
    another one for the same address. The lock is per address and not on the
    row: finishing deletes all its rows, so row locks could deadlock."""
    query = select(PendingSignup).where(PendingSignup.id == signup_id)
    row = (await db.execute(query)).scalar_one_or_none()
    if row is not None and lock:
        await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"signup:{row.email}"))))
        query = query.execution_options(populate_existing=True)
        row = (await db.execute(query)).scalar_one_or_none()
    return _detached(row) if row is not None else None


async def complete_signup(
    db: AsyncSession,
    request: SignupRequest,
    *,
    slug: str,
    full_name: str,
    password: str,
    consent_ip: str | None,
    consent_version: str,
) -> tuple[Tenant, Identity]:
    """Create the portal and the account, and use the link up."""
    tenant, _owner, identity = await signup_tenant(
        db,
        company_name=request.company_name,
        slug=slug,
        owner_email=request.email,
        owner_full_name=full_name,
        owner_password=password,
        consent_ip=consent_ip,
        consent_version=consent_version,
        plan_code=request.plan or "starter",
    )
    extra: dict[str, object] = {}
    if request.plan:
        # Named on the success page and on the billing page.
        extra["selected_plan"] = request.plan
    if request.ref:
        # Which customer portal sent them (MKT-9).
        extra["signup_ref"] = {"ref": request.ref, "t": request.ref_tenant}
    if extra:
        tenant.settings = {**(tenant.settings or {}), **extra}
    # Every link for this address is spent, not only the one that was used.
    await db.execute(delete(PendingSignup).where(PendingSignup.email == request.email))
    await db.flush()
    return tenant, identity
