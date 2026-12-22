"""Authentication business logic: login, logout, invitations, password reset.

Routes in `app.routers.public` and `app.routers.tenant_admin` call into
this module. Keeping HTTP-free helpers here makes them trivially unit-
testable with a fake DB session.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer, CustomerContact
from app.models.enums import CustomerContactRole, UserRole
from app.models.user import User
from app.security.credential_hooks import UserPasswordChanged, user_password_changed
from app.security.email_address import InvalidEmailAddress, normalize_email
from app.security.passwords import dummy_verify, hash_password, needs_rehash, verify_password
from app.security.tokens import (
    ExpiredToken,
    InvalidToken,
    TokenPurpose,
    create_token,
    verify_token,
)
from app.services import audit_service
from app.services.audit_service import SYSTEM_ACTOR, ActorInfo


class AuthError(Exception):
    """Base class for auth business errors (mapped to HTTP by routers)."""


class InvalidCredentials(AuthError):
    pass


class AccountDisabled(AuthError):
    pass


class UnverifiedIdentity(AuthError):
    """Raised when login succeeds against a User that maps to a self-
    signup Identity whose email isn't verified yet. The router should
    show a "verify your email first" page with a resend button rather
    than a generic auth error."""


class InvalidInvitation(AuthError):
    pass


class InvalidInviteAddress(InvalidInvitation):
    """The invited address is not exactly one valid e-mail address."""


@dataclass(frozen=True)
class LoginResult:
    principal_type: str  # "user" | "contact"
    principal_id: UUID
    tenant_id: UUID
    customer_id: UUID | None
    full_name: str
    email: str
    session_version: int


async def _has_unverified_identity(email: str, tenant_id: UUID) -> bool:
    """True if an unverified platform Identity for ``email`` is bound to
    ``tenant_id``. False on every error (DB down, table missing in
    self-host mode, etc.) — the gate is a UX nudge, not a security
    control, so failing open is acceptable. The actual security around
    platform-privileged actions is enforced by
    ``require_verified_identity``.

    **The membership join is load-bearing.** This used to match on email
    alone, which handed anyone a denial-of-service against a named
    person: POST /platform/signup with a staff member's address creates
    an unverified Identity, and that stranger's row then blocked the
    victim from logging into their own tenant with their own correct
    password. An Identity only speaks for a tenant it actually belongs
    to, so scope the lookup to a membership on this tenant.

    Opens a fresh owner-scoped engine because the platform tables live
    outside the tenant RLS session that ``authenticate`` runs against.
    """
    try:
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine

        from app.config import get_settings

        settings = get_settings()
        if not settings.feature_platform:
            return False
        engine = create_async_engine(settings.database_owner_url, future=True)
        try:
            async with engine.connect() as conn:
                row = (
                    await conn.execute(
                        text(
                            "SELECT 1 "
                            "FROM platform_identities i "
                            "JOIN platform_tenant_memberships m "
                            "  ON m.identity_id = i.id "
                            "WHERE i.email = :e "
                            "  AND i.email_verified_at IS NULL "
                            "  AND m.tenant_id = :tid "
                            "  AND m.is_active "
                            "LIMIT 1"
                        ),
                        {"e": email, "tid": str(tenant_id)},
                    )
                ).scalar_one_or_none()
                return row is not None
        finally:
            await engine.dispose()
    except Exception:  # pragma: no cover — failing open is the goal
        return False


def _check_password(password: str, stored_hash: str | None) -> bool:
    """``verify_password`` that takes equally long when there is no hash."""
    if not stored_hash:
        dummy_verify(password)
        return False
    return verify_password(password, stored_hash)


async def authenticate(
    db: AsyncSession,
    email: str,
    password: str,
) -> LoginResult:
    """Verify credentials against both `users` and `customer_contacts`.

    The current tenant context is already set on `db` (via RLS), so we
    only see rows for the right tenant.
    """
    email = email.strip().lower()
    if not email or not password:
        raise InvalidCredentials("email and password required")

    # Try tenant staff first.
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is not None:
        # Password FIRST, account state second. Checking ``is_active``
        # up front turned the login form into an account-existence
        # oracle: a disabled address answered "account disabled" while
        # an unknown one answered "invalid credentials", so anyone could
        # enumerate real staff addresses without knowing any password.
        # State is only disclosed to someone who proved they own it.
        if not _check_password(password, user.password_hash):
            raise InvalidCredentials()
        if not user.is_active:
            raise AccountDisabled()

        # Email-verification gate. The User row exists for two reasons:
        # (a) self-signup via /platform/signup — also creates an
        #     Identity that must be verified, OR
        # (b) staff-invite — operator manually invited a colleague and
        #     they accepted via signed token, so the email IS already
        #     proven owned (the invite link landed in their inbox).
        # Path (b) does NOT mint an Identity. So: only block when an
        # unverified Identity exists for this email AND it is actually a
        # member of *this* tenant — an unrelated signup elsewhere must
        # never lock this user out. Lookup goes through the platform-
        # owner DSN because RLS on the tenant DB session can't see the
        # platform tables.
        if await _has_unverified_identity(email, user.tenant_id):
            raise UnverifiedIdentity()

        # Opportunistically refresh stale hashes.
        if user.password_hash and needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)

        user.last_login_at = datetime.now(UTC)
        await db.flush()

        return LoginResult(
            principal_type="user",
            principal_id=user.id,
            tenant_id=user.tenant_id,
            customer_id=None,
            full_name=user.full_name,
            email=user.email,
            session_version=user.session_version,
        )

    # Otherwise look for a customer contact.
    contact = (
        await db.execute(select(CustomerContact).where(CustomerContact.email == email))
    ).scalar_one_or_none()
    if contact is None:
        dummy_verify(password)
        raise InvalidCredentials()
    # Same ordering rule as the staff branch above: prove the password
    # before disclosing that the account exists but is disabled or has a
    # pending invitation.
    if not _check_password(password, contact.password_hash):
        raise InvalidCredentials()
    if not contact.is_active:
        raise AccountDisabled()
    # An archived (blocked) customer locks out all of its contacts at
    # once, without touching each contact row (LOGIC-15).
    if not await _customer_is_active(db, contact.customer_id):
        raise AccountDisabled()
    if contact.accepted_at is None:
        raise InvalidCredentials("invitation not accepted yet")

    if contact.password_hash and needs_rehash(contact.password_hash):
        contact.password_hash = hash_password(password)

    # Staff logins have always been stamped; contact logins were not, so
    # nobody could tell an active client from one who opened the invite
    # once and never came back. See migration 1007.
    contact.last_login_at = datetime.now(UTC)

    await db.flush()

    return LoginResult(
        principal_type="contact",
        principal_id=contact.id,
        tenant_id=contact.tenant_id,
        customer_id=contact.customer_id,
        full_name=contact.full_name,
        email=contact.email,
        session_version=contact.session_version,
    )


async def _customer_is_active(db: AsyncSession, customer_id: UUID) -> bool:
    """False when the contact's customer has been archived / blocked."""
    active = (
        await db.execute(select(Customer.is_active).where(Customer.id == customer_id))
    ).scalar_one_or_none()
    return bool(active)


# ---------------------------------------------------------------- invites


def create_invitation_token(secret_key: str, *, tenant_id: UUID, contact_id: UUID) -> str:
    """Return a signed token embedding tenant + contact IDs."""
    return create_token(
        secret_key,
        TokenPurpose.INVITE,
        {"tid": str(tenant_id), "cid": str(contact_id)},
    )


def decode_invitation_token(
    secret_key: str, token: str, *, max_age_seconds: int
) -> tuple[UUID, UUID]:
    """Return `(tenant_id, contact_id)` or raise `InvalidInvitation`."""
    try:
        payload = verify_token(secret_key, TokenPurpose.INVITE, token, max_age_seconds)
    except (InvalidToken, ExpiredToken) as exc:
        raise InvalidInvitation(str(exc)) from exc
    try:
        return UUID(payload["tid"]), UUID(payload["cid"])
    except (KeyError, ValueError) as exc:
        raise InvalidInvitation("malformed payload") from exc


async def accept_invitation(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    contact_id: UUID,
    password: str,
) -> CustomerContact:
    """Finalise an invitation by setting the password and `accepted_at`."""
    contact = (
        await db.execute(select(CustomerContact).where(CustomerContact.id == contact_id))
    ).scalar_one_or_none()

    if contact is None:
        raise InvalidInvitation("unknown contact")
    if contact.tenant_id != tenant_id:
        raise InvalidInvitation("tenant mismatch")
    if not contact.is_active:
        raise InvalidInvitation("contact disabled")
    if not await _customer_is_active(db, contact.customer_id):
        raise InvalidInvitation("customer archived")
    # Invitation tokens are valid for 7 days. Once accepted they must
    # NOT be replayable — otherwise an attacker who grabs the link out
    # of an email (shared inbox, forwarded screenshot, browser history
    # on a shared computer) can overwrite the contact's password and
    # take over the account. Mirrors the same guard on accept_staff_invite.
    if contact.accepted_at is not None:
        raise InvalidInvitation("invitation already accepted")

    if len(password) < 8:
        raise InvalidInvitation("password must be at least 8 characters")

    contact.password_hash = hash_password(password)
    contact.accepted_at = datetime.now(UTC)
    contact.session_version += 1  # invalidate any pre-existing sessions
    await db.flush()
    return contact


def _invite_address(raw: str) -> str:
    try:
        return normalize_email(raw)
    except InvalidEmailAddress as exc:
        raise InvalidInviteAddress("invalid e-mail address") from exc


async def invite_customer_contact(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    customer_id: UUID,
    email: str,
    full_name: str,
    phone: str | None = None,
    role: CustomerContactRole = CustomerContactRole.CUSTOMER_USER,
) -> CustomerContact:
    """Create a new contact row in `invited` state.

    The caller is responsible for generating the signed token and
    enqueueing the email via BackgroundTasks.
    """
    # Validate that the target customer exists in the current tenant.
    customer = (
        await db.execute(select(Customer).where(Customer.id == customer_id))
    ).scalar_one_or_none()
    if customer is None:
        raise InvalidInvitation("unknown customer")

    address = _invite_address(email)

    # Plan-limit gate. Only kicks in when the tenant has a subscription
    # to a plan with a non-NULL ``max_contacts`` cap; community / unlimited
    # / self-hosted tenants fall through silently (see ensure_within_limit).
    from app.platform.usage import ensure_within_limit

    await ensure_within_limit(db, tenant_id=tenant_id, metric="contacts")

    contact = CustomerContact(
        tenant_id=tenant_id,
        customer_id=customer_id,
        email=address,
        full_name=full_name.strip(),
        phone=phone,
        role=role,
        invited_at=datetime.now(UTC),
    )
    db.add(contact)
    await db.flush()
    return contact


# ----------------------------------------------------- staff invite flow


def create_staff_invite_token(secret_key: str, *, tenant_id: UUID, user_id: UUID) -> str:
    """Return a signed token embedding tenant + user IDs for staff accept."""
    return create_token(
        secret_key,
        TokenPurpose.STAFF_INVITE,
        {"tid": str(tenant_id), "uid": str(user_id)},
    )


def decode_staff_invite_token(
    secret_key: str, token: str, *, max_age_seconds: int
) -> tuple[UUID, UUID]:
    try:
        payload = verify_token(secret_key, TokenPurpose.STAFF_INVITE, token, max_age_seconds)
    except (InvalidToken, ExpiredToken) as exc:
        raise InvalidInvitation(str(exc)) from exc
    try:
        return UUID(payload["tid"]), UUID(payload["uid"])
    except (KeyError, ValueError) as exc:
        raise InvalidInvitation("malformed payload") from exc


async def invite_tenant_staff(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    email: str,
    full_name: str,
    role: UserRole = UserRole.TENANT_STAFF,
    audit_actor: ActorInfo | None = None,
) -> User:
    """Create a staff user in an inactive-until-accepted state.

    The row is inserted with `password_hash=NULL`; the recipient sets it
    themselves via `/invite/staff?token=...`. `is_active` stays True so
    the subsequent login works right after accept.
    """
    address = _invite_address(email)

    # Plan-limit gate. See ensure_within_limit for the semantics — this
    # throws PlanLimitExceeded which the router translates into a
    # friendly 402 with an upgrade CTA.
    from app.platform.usage import ensure_within_limit

    await ensure_within_limit(db, tenant_id=tenant_id, metric="users")

    user = User(
        tenant_id=tenant_id,
        email=address,
        full_name=full_name.strip(),
        password_hash=None,
        role=role,
    )
    db.add(user)
    await db.flush()
    await audit_service.record(
        db,
        action="user.invited",
        entity_type="user",
        entity_id=user.id,
        entity_label=user.email,
        actor=audit_actor or SYSTEM_ACTOR,
        after={"email": user.email, "role": user.role.value},
        tenant_id=tenant_id,
    )
    return user


async def accept_staff_invite(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    user_id: UUID,
    password: str,
) -> User:
    """Finalise a staff invitation by setting the password."""
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise InvalidInvitation("unknown user")
    if user.tenant_id != tenant_id:
        raise InvalidInvitation("tenant mismatch")
    if not user.is_active:
        raise InvalidInvitation("user disabled")
    if user.password_hash is not None:
        # Re-accepting a completed invite would reset the password silently
        # from whoever grabbed the URL — block that.
        raise InvalidInvitation("invitation already accepted")
    if len(password) < 8:
        raise InvalidInvitation("password must be at least 8 characters")

    user.password_hash = hash_password(password)
    user.session_version += 1
    await db.flush()
    return user


async def change_user_password(
    db: AsyncSession,
    *,
    user: User,
    current_password: str,
    new_password: str,
    audit_actor: ActorInfo | None = None,
) -> User:
    """Self-service password change for tenant staff.

    Bumps `session_version` so any other logged-in sessions are
    invalidated on the next request.
    """
    if not verify_password(current_password, user.password_hash):
        raise InvalidCredentials("current password is incorrect")
    if len(new_password) < 8:
        raise InvalidCredentials("new password must be at least 8 characters")
    user.password_hash = hash_password(new_password)
    user.session_version += 1
    await db.flush()
    await audit_service.record(
        db,
        action="user.password_changed",
        entity_type="user",
        entity_id=user.id,
        entity_label=user.email,
        actor=audit_actor or SYSTEM_ACTOR,
        tenant_id=user.tenant_id,
    )
    # Last step: it commits on its own connection (platform account).
    await user_password_changed(
        UserPasswordChanged(
            tenant_id=user.tenant_id,
            user_id=user.id,
            email=user.email,
            new_password_hash=user.password_hash,
            current_password=current_password,
        )
    )
    return user


async def change_contact_password(
    db: AsyncSession,
    *,
    contact: CustomerContact,
    current_password: str,
    new_password: str,
    audit_actor: ActorInfo | None = None,
) -> CustomerContact:
    """Self-service password change for a customer contact.

    Mirrors :func:`change_user_password` but for the
    ``customer_contacts`` row. Bumps ``session_version`` so any other
    sessions for the same contact (e.g. an old browser tab) fail on
    the next request.
    """
    if not contact.password_hash:
        # Defensive — should never happen for a contact who can log in.
        raise InvalidCredentials("contact has no password set")
    if not verify_password(current_password, contact.password_hash):
        raise InvalidCredentials("current password is incorrect")
    if len(new_password) < 8:
        raise InvalidCredentials("new password must be at least 8 characters")
    contact.password_hash = hash_password(new_password)
    contact.session_version += 1
    await db.flush()
    await audit_service.record(
        db,
        action="contact.password_changed",
        entity_type="contact",
        entity_id=contact.id,
        entity_label=contact.email,
        actor=audit_actor or SYSTEM_ACTOR,
        tenant_id=contact.tenant_id,
    )
    return contact


# ---------------------------------------------------- password reset flow


def create_password_reset_token(
    secret_key: str,
    *,
    tenant_id: UUID,
    principal_type: str,
    principal_id: UUID,
    session_version: int,
) -> str:
    """Mint a password-reset token bound to the principal's current
    ``session_version`` so the token is single-use.

    On consumption the service bumps ``session_version`` — a second
    attempt with the same token then sees ``token.sv != row.sv`` and
    is rejected. Also, any unrelated event that bumps ``session_version``
    (a login-change, a manual admin reset, or the user accepting a
    fresh invitation) invalidates outstanding reset tokens automatically.
    """
    return create_token(
        secret_key,
        TokenPurpose.PASSWORD_RESET,
        {
            "tid": str(tenant_id),
            "pt": principal_type,
            "pid": str(principal_id),
            "sv": int(session_version),
        },
    )


def decode_password_reset_token(
    secret_key: str, token: str, *, max_age_seconds: int
) -> tuple[UUID, str, UUID, int]:
    try:
        payload = verify_token(secret_key, TokenPurpose.PASSWORD_RESET, token, max_age_seconds)
    except (InvalidToken, ExpiredToken) as exc:
        raise InvalidInvitation(str(exc)) from exc
    try:
        return (
            UUID(payload["tid"]),
            str(payload["pt"]),
            UUID(payload["pid"]),
            int(payload.get("sv", 0)),
        )
    except (KeyError, ValueError) as exc:
        raise InvalidInvitation("malformed payload") from exc


async def find_principal_by_email(
    db: AsyncSession, email: str
) -> tuple[str, User | CustomerContact] | None:
    """Return ("user"|"contact", row) matching the e-mail in current tenant."""
    email = email.strip().lower()
    if not email:
        return None
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is not None and user.is_active:
        return "user", user
    contact = (
        await db.execute(select(CustomerContact).where(CustomerContact.email == email))
    ).scalar_one_or_none()
    if contact is not None and contact.is_active:
        return "contact", contact
    return None


async def reset_password_with_token(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    principal_type: str,
    principal_id: UUID,
    new_password: str,
    token_session_version: int,
) -> str:
    """Set a new password for the target principal + bump session_version.

    Returns the principal's e-mail address.

    Rejects a token whose embedded ``session_version`` no longer matches
    the principal's current value — this is what makes the reset link
    one-shot. A successful call bumps ``session_version``, so a second
    call with the same token sees a mismatch and raises.
    """
    if len(new_password) < 8:
        raise InvalidInvitation("password must be at least 8 characters")
    row: User | CustomerContact | None
    if principal_type == "user":
        row = (await db.execute(select(User).where(User.id == principal_id))).scalar_one_or_none()
    elif principal_type == "contact":
        row = (
            await db.execute(select(CustomerContact).where(CustomerContact.id == principal_id))
        ).scalar_one_or_none()
    else:
        raise InvalidInvitation("bad principal type")

    if row is None or row.tenant_id != tenant_id or not row.is_active:
        raise InvalidInvitation("unknown principal")

    # Token is bound to the session_version at mint time. If anything
    # bumped it since (a previous reset, a password change, a contact
    # accepting their invite), this token is stale and must not work.
    if row.session_version != token_session_version:
        raise InvalidInvitation("token already used or superseded")

    row.password_hash = hash_password(new_password)
    row.session_version += 1
    if isinstance(row, CustomerContact) and row.accepted_at is None:
        row.accepted_at = datetime.now(UTC)
    await db.flush()

    # Audit row — symmetric with auth.login (commit 3caefe3). Logged
    # under the *target* principal as actor; the reset is a self-service
    # flow, even though the token landed via email rather than via a
    # signed-in session. Pass tenant_id explicitly because the password
    # reset endpoint can be hit before the tenant context is set on the
    # session (the function is also called from unit tests with a fresh
    # session, no app.tenant_id GUC).
    label = getattr(row, "email", None) or str(principal_id)
    # principal_type is "user" or "contact" by construction (callers
    # pass the literal); cast tightens it to ActorType for the typing
    # check while keeping runtime behaviour identical.
    from typing import cast as _cast

    from app.services.audit_service import ActorType

    await audit_service.record(
        db,
        action="auth.password_reset",
        entity_type=principal_type,
        entity_id=principal_id,
        entity_label=label,
        actor=ActorInfo(
            type=_cast(ActorType, principal_type),
            id=principal_id,
            label=label,
        ),
        tenant_id=tenant_id,
    )
    if isinstance(row, User):
        # Last step: it commits on its own connection (platform account).
        await user_password_changed(
            UserPasswordChanged(
                tenant_id=row.tenant_id,
                user_id=row.id,
                email=row.email,
                new_password_hash=row.password_hash or "",
            )
        )
    return row.email
