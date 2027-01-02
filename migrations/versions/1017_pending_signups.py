"""``platform_pending_signups``: signups waiting for the e-mail link.

A portal and an account are created only after the link is opened, so a bot
that sends the form leaves nothing behind but a row here for a week.

Revision ID: 1017_pending_signups
Revises: 1016_confirmed_price_basis
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "1017_pending_signups"
down_revision: str | Sequence[str] | None = "1016_confirmed_price_basis"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    now = sa.text("now()")
    op.create_table(
        "platform_pending_signups",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("company_name", sa.String(255), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("plan", sa.String(32), nullable=False, server_default=""),
        sa.Column("ref", sa.String(32), nullable=False, server_default=""),
        sa.Column("ref_tenant", sa.String(64), nullable=False, server_default=""),
        sa.Column("terms_accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("terms_accepted_version", sa.String(32), nullable=False, server_default=""),
        sa.Column("terms_accepted_ip", sa.String(45), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.PrimaryKeyConstraint("id", name="pk_platform_pending_signups"),
    )
    op.create_index("ix_platform_pending_signups_email", "platform_pending_signups", ["email"])
    # Only the platform (owner) session uses it. The bootstrap SQL grants new
    # tables to the app role by default, and a tenant request has no business
    # reading other people's signups.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'portal_app') THEN
                REVOKE ALL ON platform_pending_signups FROM portal_app;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.drop_table("platform_pending_signups")
