"""What the app's own database role may do (audit 2026-12-22, F-SEC-004).

``docker/postgres-init.sql`` opens every new table to ``portal_app`` by
default, so a "GRANT SELECT, INSERT" in a migration restricts nothing by
itself. Only the resulting privileges count.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.postgres

ALL = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")


@pytest.mark.parametrize(
    ("table", "allowed"),
    [("email_outbox", set()), ("audit_events", {"SELECT", "INSERT"})],
)
async def test_portal_app_privileges(owner_engine, table, allowed) -> None:
    async with owner_engine.connect() as conn:
        granted = {
            p
            for p in ALL
            if (
                await conn.execute(
                    text("SELECT has_table_privilege('portal_app', :t, :p)"), {"t": table, "p": p}
                )
            ).scalar_one()
        }
    assert granted == allowed
