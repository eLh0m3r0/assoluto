"""Audit 2026-12-22: columns and grants the fixes need.

* ``order_attachments.is_internal`` (F-BIZ-003) — a staff photo can stay
  inside the workshop. Existing files stay visible to the customer.
* ``orders.confirmed_price_note`` (F-BIZ-006) — the price note as it read
  when the order was confirmed. NULL on orders confirmed earlier: the
  text shown back then is unknown, so readers fall back to the live note.
* ``platform_subscriptions.agreed_price_cents`` (F-BIZ-008) — monthly
  price agreed with this tenant (founding programme); NULL = list price.
* ``platform_subscriptions.continue_requested_at`` (F-BIZ-001) — the
  tenant asked to continue and waits for the operator's invoice.
* ``email_outbox.reply_to`` (F-BIZ-013).
* ``portal_app`` loses every right on ``email_outbox`` and UPDATE/DELETE
  on ``audit_events`` (F-SEC-004). ``docker/postgres-init.sql`` sets
  default privileges, so tables created by migrations were granted to
  the app role automatically, against both tables' documented contract.

Revision ID: 1015_audit_2026_12_22
Revises: 1014_renumber_item_positions
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "1015_audit_2026_12_22"
down_revision: str | Sequence[str] | None = "1014_renumber_item_positions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _if_app_role(statement: str) -> str:
    """Run ``statement`` only where the ``portal_app`` role exists."""
    return (
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'portal_app') THEN "
        f"{statement}; END IF; END $$"
    )


def upgrade() -> None:
    op.add_column(
        "order_attachments",
        sa.Column("is_internal", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("orders", sa.Column("confirmed_price_note", sa.Text(), nullable=True))
    op.add_column(
        "platform_subscriptions", sa.Column("agreed_price_cents", sa.Integer(), nullable=True)
    )
    op.add_column(
        "platform_subscriptions",
        sa.Column("continue_requested_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("email_outbox", sa.Column("reply_to", sa.String(320), nullable=True))
    op.execute(_if_app_role("REVOKE ALL ON email_outbox FROM portal_app"))
    op.execute(_if_app_role("REVOKE UPDATE, DELETE ON audit_events FROM portal_app"))


def downgrade() -> None:
    # The grants are not restored: nothing in the app ever relied on them.
    op.drop_column("email_outbox", "reply_to")
    op.drop_column("platform_subscriptions", "continue_requested_at")
    op.drop_column("platform_subscriptions", "agreed_price_cents")
    op.drop_column("orders", "confirmed_price_note")
    op.drop_column("order_attachments", "is_internal")
