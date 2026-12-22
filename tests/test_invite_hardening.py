"""Who can be invited, how often, and what a refusal reveals
(audit 2026-12-22, F-SEC-005 and F-SEC-009)."""

from __future__ import annotations

from urllib.parse import unquote
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.email.sender import CaptureSender
from app.models.customer import CustomerContact
from app.models.enums import CustomerContactRole
from app.security import email_throttle
from app.security.email_address import InvalidEmailAddress, normalize_email, safe_reply_to

BAD = [
    "a@x.cz, b@y.cz",
    "a@x.cz;b@y.cz",
    "a@x.cz b@y.cz",
    "Jan <a@x.cz>",
    "a@x.cz\r\nBcc: b@y.cz",
    "a@localhost",
    "a@",
    "",
    "žluťoučký@x.cz",
]


@pytest.mark.parametrize("raw", BAD)
def test_only_one_bare_address_is_accepted(raw) -> None:
    with pytest.raises(InvalidEmailAddress):
        normalize_email(raw)
    assert safe_reply_to(raw) is None


def test_usual_addresses_are_normalised() -> None:
    assert normalize_email("  Jan.Novak+x@Firma.CZ ") == "jan.novak+x@firma.cz"
    assert normalize_email("sklad@firma.local") == "sklad@firma.local"
    assert safe_reply_to(None) is None


def test_trial_tenants_have_the_tighter_cap() -> None:
    trial, paid = uuid4(), uuid4()
    assert sum(email_throttle.tenant_may_invite(trial, "trialing") for _ in range(300)) == 50
    assert sum(email_throttle.tenant_may_invite(paid, "active") for _ in range(300)) == 200
    assert email_throttle.tenant_may_invite(uuid4(), None)  # self-hosted, another tenant


def _capture(client) -> CaptureSender:
    capture = CaptureSender()
    client._transport.app.state.email_sender = capture
    return capture


@pytest.fixture
async def shop(owner_engine, demo_tenant) -> dict:
    from tests.test_customers_growth import _seed

    return await _seed(owner_engine, demo_tenant.id)


async def _login(client, email: str) -> None:
    from tests.test_customers_growth import _login as login

    await login(client, email)


@pytest.mark.postgres
async def test_two_addresses_in_one_field_invite_nobody(tenant_client, owner_engine, shop) -> None:
    capture = _capture(tenant_client)
    two = {"email": "a@x.cz, b@y.cz", "full_name": "Two"}
    await _login(tenant_client, "owner@4mex.cz")
    contact = await tenant_client.post(f"/app/customers/{shop['customer'].id}/contacts", data=two)
    assert contact.status_code in (303, 400)
    staff = await tenant_client.post("/app/admin/users/invite", data=two)
    assert staff.status_code == 303 and "error=" in staff.headers["location"]
    await _login(tenant_client, "sefka@ukazkova.cz")
    team = await tenant_client.post("/app/me/team/invite", data=two)
    assert "error=" in team.headers["location"]

    assert capture.outbox == []
    async with owner_engine.connect() as conn:
        for table in ("users", "customer_contacts"):
            count = await conn.execute(text(f"SELECT count(*) FROM {table} WHERE email LIKE '%,%'"))
            assert count.scalar_one() == 0


@pytest.mark.postgres
async def test_daily_cap_covers_every_way_to_send_an_invitation(
    tenant_client, shop, monkeypatch
) -> None:
    capture = _capture(tenant_client)
    monkeypatch.setattr(
        email_throttle,
        "TENANT_INVITE_THROTTLE",
        email_throttle.EmailThrottle(max_attempts=1, window_seconds=3600),
    )
    await _login(tenant_client, "owner@4mex.cz")
    contacts = f"/app/customers/{shop['customer'].id}/contacts"
    ok = await tenant_client.post(contacts, data={"email": "one@x.cz", "full_name": "One"})
    assert ok.status_code == 303 and "error=" not in ok.headers["location"]
    assert len(capture.outbox) == 1

    for url, data in (
        (contacts, {"email": "two@x.cz", "full_name": "Two"}),
        ("/app/admin/users/invite", {"email": "three@x.cz", "full_name": "Three"}),
    ):
        refused = await tenant_client.post(url, data=data)
        assert refused.status_code == 303 and "error=" in refused.headers["location"], url
    await _login(tenant_client, "sefka@ukazkova.cz")
    refused = await tenant_client.post(
        "/app/me/team/invite", data={"email": "four@x.cz", "full_name": "Four"}
    )
    assert "error=" in refused.headers["location"]
    assert len(capture.outbox) == 1


@pytest.mark.postgres
async def test_client_admin_does_not_learn_about_other_clients(
    tenant_client, owner_engine, demo_tenant, shop
) -> None:
    capture = _capture(tenant_client)
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session, session.begin():
        session.add(
            CustomerContact(
                tenant_id=demo_tenant.id,
                customer_id=shop["other"].id,
                email="nakup@vzorova.cz",
                full_name="Someone Else",
                role=CustomerContactRole.CUSTOMER_USER,
            )
        )
    await _login(tenant_client, "sefka@ukazkova.cz")

    async def invite(email: str) -> str:
        resp = await tenant_client.post(
            "/app/me/team/invite", data={"email": email, "full_name": "X"}
        )
        return unquote(resp.headers["location"])

    foreign = await invite("nakup@vzorova.cz")
    own = await invite("technik@ukazkova.cz")
    assert "error=" in foreign and "error=" in own
    assert foreign != own  # a colleague is named as such…
    assert "exist" not in foreign.lower()  # …a stranger is not
    assert capture.outbox == []

    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT entity_label, actor_type FROM audit_events "
                    "WHERE action = 'customer_contact.invite_refused'"
                )
            )
        ).all()
    assert [tuple(r) for r in rows] == [("nakup@vzorova.cz", "contact")]

    # The supplier's audit page shows it with words, not a code.
    await _login(tenant_client, "owner@4mex.cz")
    page = await tenant_client.get("/app/admin/audit")
    assert "nakup@vzorova.cz" in page.text
