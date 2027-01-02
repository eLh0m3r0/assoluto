"""Platform-level (cross-tenant) ORM models.

These tables are intentionally NOT tenant-scoped — an `Identity` row
represents a single human being, regardless of how many tenants they
can access. `TenantMembership` links a global identity to a concrete
User or CustomerContact in a specific tenant.

None of these tables are protected by Row-Level Security: the
platform package runs as the `portal` role (table owner) via the
owner DSN, so RLS is bypassed automatically for tenant-owned tables
it touches.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import TimestampMixin


class Identity(Base, TimestampMixin):
    """A globally unique person who can log in to the hosted platform.

    Email is the primary key at the identity layer — only one platform
    account per e-mail regardless of how many tenants it's linked to.
    """

    __tablename__ = "platform_identities"
    __table_args__ = (UniqueConstraint("email", name="uq_platform_identities_email"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)

    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    is_platform_admin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Bumped on password reset (and any future "log me out everywhere").
    # Embedded in the platform session cookie and in password-reset
    # tokens, so a reset both kills live sessions and makes the reset
    # link single-use — the platform half of CLAUDE.md §14, which used
    # to exist only in the tenant flow. See migration 1007.
    session_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    # Self-signup lifecycle fields (see migration 1002).
    email_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    terms_accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Which version of the ToS + Privacy document was ticked at
    # signup. Operators can bump ``LEGAL_DOC_VERSION`` and re-prompt
    # existing users to "re-consent" when the document changes.
    terms_accepted_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Source IP from the consent submission. Strengthens the GDPR
    # audit trail ("who accepted what, where, when"). Stored via
    # Postgres ``inet`` — see migration 0013.
    terms_accepted_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)


class TenantMembership(Base, TimestampMixin):
    """Link between an Identity and a specific tenant.

    Exactly one of `user_id` / `contact_id` is set: either the identity
    is a tenant staff member OR a customer contact in this tenant.
    A single identity can have at most one membership of each kind per
    tenant.
    """

    __tablename__ = "platform_tenant_memberships"
    __table_args__ = (
        UniqueConstraint(
            "identity_id",
            "tenant_id",
            "user_id",
            "contact_id",
            name="uq_platform_tm_identity_tenant_targets",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)

    identity_id: Mapped[UUID] = mapped_column(
        ForeignKey("platform_identities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
    )
    contact_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("customer_contacts.id", ondelete="CASCADE"),
        nullable=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    # How this membership came to exist: ``"member"`` for the normal
    # signup / invite path, ``"support"`` when a platform admin opted
    # themselves in via /platform/admin/tenants/{id}/support-access.
    # Surfaced in /platform/select-tenant + /platform/admin/tenants so
    # the user can see (and the platform admin can revoke) the access.
    access_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="member", server_default="member"
    )


# Constants for ``TenantMembership.access_type``. Module-level strings
# so they serialise trivially in templates and audit diffs without
# ``MyEnum.FOO.value`` ceremony.
MEMBERSHIP_ACCESS_MEMBER = "member"
MEMBERSHIP_ACCESS_SUPPORT = "support"


class PendingSignup(Base, TimestampMixin):
    """A signup form that was sent but not confirmed from the mailbox yet.

    Nothing else exists until the link in the e-mail is opened and a
    password chosen: no portal, no account. Rows nobody confirms are deleted
    after a week (``periodic.cleanup_abandoned_signups``).
    """

    __tablename__ = "platform_pending_signups"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    plan: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    ref: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    ref_tenant: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    # The consent was given on the form, so it is recorded from there.
    terms_accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    terms_accepted_version: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    terms_accepted_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
