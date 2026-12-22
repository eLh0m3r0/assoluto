"""A session cookie that opens nothing must never cause a redirect loop.

Audit 2026-12-22, F-UX-001: after signing out (or changing the password)
on one device, every other device looped ``/app`` ↔ ``/auth/login`` until
its cookie expired, because the public pages trusted the cookie's
signature while ``/app`` also checked ``session_version`` and the
account's state. The older variant of the same bug — a cookie signed for
another tenant — is covered here too (CLAUDE.md §13).
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.customer import Customer, CustomerContact
from app.models.enums import CustomerContactRole, UserRole
from app.models.user import User
from app.security.passwords import hash_password
from app.security.session import SESSION_COOKIE_NAME, SessionData, _serializer

pytestmark = pytest.mark.postgres

PASSWORD = "correct-horse-battery"
PUBLIC_PAGES = ("/", "/auth/login", "/auth/password-reset")


@pytest.fixture
async def people(owner_engine, demo_tenant) -> dict:
    from datetime import UTC, datetime

    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session, session.begin():
        customer = Customer(tenant_id=demo_tenant.id, name="ACME")
        session.add(customer)
        await session.flush()
        user = User(
            tenant_id=demo_tenant.id,
            email="staff@4mex.cz",
            full_name="Staff",
            role=UserRole.TENANT_ADMIN,
            password_hash=hash_password(PASSWORD),
        )
        contact = CustomerContact(
            tenant_id=demo_tenant.id,
            customer_id=customer.id,
            email="contact@acme.cz",
            full_name="Contact",
            role=CustomerContactRole.CUSTOMER_USER,
            password_hash=hash_password(PASSWORD),
            accepted_at=datetime.now(UTC),
        )
        session.add_all([user, contact])
    return {"user": user, "contact": contact, "customer": customer}


async def _login(client, email: str, password: str = PASSWORD) -> str:
    client.cookies.delete(SESSION_COOKIE_NAME)
    resp = await client.post("/auth/login", data={"email": email, "password": password})
    assert resp.status_code == 303, resp.text
    return client.cookies[SESSION_COOKIE_NAME]


async def _assert_other_device_can_sign_in(client, cookie: str) -> None:
    """The device still holding ``cookie`` sees a page, not a bounce."""
    headers = {"accept": "text/html"}
    for page in PUBLIC_PAGES:
        client.cookies.delete(SESSION_COOKIE_NAME)
        client.cookies.set(SESSION_COOKIE_NAME, cookie)
        resp = await client.get(page, headers=headers)
        assert resp.status_code == 200, (page, resp.headers.get("location"))
        cleared = resp.headers.get_list("set-cookie")
        assert any(c.startswith(f"{SESSION_COOKIE_NAME}=") and "Max-Age=0" in c for c in cleared), (
            page
        )

    # And the whole journey ends on the login form.
    client.cookies.delete(SESSION_COOKIE_NAME)
    client.cookies.set(SESSION_COOKIE_NAME, cookie)
    resp = await client.get("/app", headers=headers, follow_redirects=True)
    assert resp.status_code == 200
    assert resp.url.path == "/auth/login"


@pytest.mark.parametrize("who", ["user", "contact"])
async def test_logout_elsewhere(tenant_client, people, who) -> None:
    email = people[who].email
    other_device = await _login(tenant_client, email)
    await _login(tenant_client, email)
    await tenant_client.post("/auth/logout")
    await _assert_other_device_can_sign_in(tenant_client, other_device)


@pytest.mark.parametrize(
    ("who", "url"),
    [("user", "/app/admin/profile/password"), ("contact", "/app/me/profile/password")],
)
async def test_password_changed_elsewhere(tenant_client, people, who, url) -> None:
    email = people[who].email
    other_device = await _login(tenant_client, email)
    await _login(tenant_client, email)
    new = "another-Horse-battery-9"
    resp = await tenant_client.post(
        url,
        data={
            "current_password": PASSWORD,
            "new_password": new,
            "new_password_confirm": new,
            "password_confirm": new,
        },
    )
    assert resp.status_code in (200, 303), resp.text
    await _assert_other_device_can_sign_in(tenant_client, other_device)


@pytest.mark.parametrize(
    ("who", "sql"),
    [
        ("user", "UPDATE users SET is_active = false WHERE id = :id"),
        ("contact", "UPDATE customer_contacts SET is_active = false WHERE id = :id"),
    ],
)
async def test_disabled_account(tenant_client, owner_engine, people, who, sql) -> None:
    cookie = await _login(tenant_client, people[who].email)
    async with owner_engine.begin() as conn:
        await conn.execute(text(sql), {"id": people[who].id})
    await _assert_other_device_can_sign_in(tenant_client, cookie)


async def test_archived_customer(tenant_client, people) -> None:
    contact_cookie = await _login(tenant_client, people["contact"].email)
    await _login(tenant_client, people["user"].email)
    resp = await tenant_client.post(f"/app/customers/{people['customer'].id}/archive")
    assert resp.status_code == 303
    await _assert_other_device_can_sign_in(tenant_client, contact_cookie)
    # Still dead — and still no loop — once the customer is restored.
    await _login(tenant_client, people["user"].email)
    await tenant_client.post(f"/app/customers/{people['customer'].id}/unarchive")
    tenant_client.cookies.delete(SESSION_COOKIE_NAME)
    tenant_client.cookies.set(SESSION_COOKIE_NAME, contact_cookie)
    resp = await tenant_client.get("/app", headers={"accept": "text/html"}, follow_redirects=True)
    assert resp.status_code == 200


async def test_cookie_of_another_tenant_and_tampered_cookie(
    tenant_client, settings, people
) -> None:
    foreign = _serializer(settings.app_secret_key).dumps(
        SessionData(
            principal_type="user",
            principal_id=str(people["user"].id),
            tenant_id=str(uuid4()),
            session_version=people["user"].session_version,
        ).to_dict()
    )
    await _assert_other_device_can_sign_in(tenant_client, foreign)
    await _assert_other_device_can_sign_in(tenant_client, foreign + "xxxx")


@pytest.mark.parametrize("who", ["user", "contact"])
async def test_live_session_is_still_sent_to_the_portal(tenant_client, people, who) -> None:
    await _login(tenant_client, people[who].email)
    for page in PUBLIC_PAGES:
        resp = await tenant_client.get(page)
        assert resp.status_code == 303, page
        assert resp.headers["location"].startswith("/app")
