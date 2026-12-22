"""``orders.confirmed_price_basis``: were the agreed prices net or gross?

Kept with the confirmation, next to ``confirmed_price_note``, so that a
later change of the tenant's VAT setting does not change what the
accounting export says about orders agreed before it. NULL on orders
confirmed earlier; the export then uses the tenant's setting.

Revision ID: 1016_confirmed_price_basis
Revises: 1015_audit_2026_12_22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "1016_confirmed_price_basis"
down_revision: str | Sequence[str] | None = "1015_audit_2026_12_22"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("confirmed_price_basis", sa.String(10), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "confirmed_price_basis")
