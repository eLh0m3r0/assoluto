"""Bulk status transitions on the orders list (§3 of ultraplan).

These tests drive the real app through ``POST /app/orders/bulk/transition``
to ensure that:

* Staff can transition a batch of orders in one request, and every
  order picks up ``transition_order``'s side effects (status change,
  ``OrderStatusHistory`` row, timestamp setters).
* Partial failures (mix of valid + already-in-target statuses) do not
  roll back the successful ones — ``BulkResult`` surfaces the failures.
* Customer contacts are forbidden (403) — the route uses
  ``require_tenant_staff``.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.customer import Customer, CustomerContact
from app.models.enums import CustomerContactRole, OrderStatus, UserRole
from app.models.order import Order, OrderItem, OrderStatusHistory
from app.models.user import User
from app.security.passwords import hash_password

pytestmark = pytest.mark.postgres


async def _seed_everyone(owner_engine, tenant_id: UUID) -> dict:
    """Seed a staff user, a customer, and an accepted contact."""
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session, session.begin():
        staff = User(
            id=uuid4(),
            tenant_id=tenant_id,
            email="staff@4mex.cz",
            full_name="Staff User",
            role=UserRole.TENANT_ADMIN,
            password_hash=hash_password("staffpass"),
        )
        customer = Customer(id=uuid4(), tenant_id=tenant_id, name="ACME", ico="12345678")
        session.add_all([staff, customer])
        await session.flush()

        contact = CustomerContact(
            id=uuid4(),
            tenant_id=tenant_id,
            customer_id=customer.id,
            email="jan@acme.cz",
            full_name="Jan Novák",
            role=CustomerContactRole.CUSTOMER_ADMIN,
            password_hash=hash_password("contactpass"),
            invited_at=datetime.now(),
            accepted_at=datetime.now(),
        )
        session.add(contact)
        await session.flush()

        return {"staff": staff, "customer": customer, "contact": contact}


async def _login(client: AsyncClient, email: str, password: str) -> None:
    resp = await client.post(
        "/auth/login",
        data={"email": email, "password": password},
        follow_redirects=False,
    )
    assert resp.status_code == 303, resp.text


async def _logout(client: AsyncClient) -> None:
    await client.post("/auth/logout", follow_redirects=False)
    client.cookies.clear()


async def _create_draft_order(client: AsyncClient, title: str) -> UUID:
    """Contact-authored draft order; returns the new order's UUID."""
    resp = await client.post(
        "/app/orders",
        data={"title": title},
        follow_redirects=False,
    )
    assert resp.status_code == 303, resp.text
    return UUID(resp.headers["location"].rsplit("/", 1)[-1].split("?", 1)[0])


async def _orders_by_ids(owner_engine, ids: list[UUID]) -> list[Order]:
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session:
        result = await session.execute(select(Order).where(Order.id.in_(ids)))
        return list(result.scalars().all())


async def _status_history_count(owner_engine, order_id: UUID) -> int:
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session:
        rows = (
            (
                await session.execute(
                    select(OrderStatusHistory).where(OrderStatusHistory.order_id == order_id)
                )
            )
            .scalars()
            .all()
        )
        return len(list(rows))


# ---------------------------------------------------------------------- tests


async def test_bulk_transition_three_drafts_to_submitted(
    tenant_client: AsyncClient, owner_engine, demo_tenant
) -> None:
    """Happy path: 3 DRAFT orders → SUBMITTED via one bulk POST."""
    await _seed_everyone(owner_engine, demo_tenant.id)

    # Contact creates three drafts (simplest way to get orders on the tenant).
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    ids = [await _create_draft_order(tenant_client, f"Bulk draft {i}") for i in range(3)]
    await _logout(tenant_client)

    # Staff submits all three in one request.
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    resp = await tenant_client.post(
        "/app/orders/bulk/transition",
        data={"order_ids": [str(i) for i in ids], "to_status": "submitted"},
        follow_redirects=False,
    )
    assert resp.status_code == 303, resp.text
    assert resp.headers["location"].startswith("/app/orders?notice=")

    orders = await _orders_by_ids(owner_engine, ids)
    assert len(orders) == 3
    for o in orders:
        assert o.status == OrderStatus.SUBMITTED
        assert o.submitted_at is not None
        # One history row for DRAFT creation + one for SUBMITTED transition.
        assert await _status_history_count(owner_engine, o.id) == 2


async def test_bulk_transition_partial_failure(
    tenant_client: AsyncClient, owner_engine, demo_tenant
) -> None:
    """Orders already in the target status fail; the rest still commit."""
    await _seed_everyone(owner_engine, demo_tenant.id)

    await _login(tenant_client, "jan@acme.cz", "contactpass")
    ids = [await _create_draft_order(tenant_client, f"Partial {i}") for i in range(3)]
    await _logout(tenant_client)

    await _login(tenant_client, "staff@4mex.cz", "staffpass")

    # Move the first order to SUBMITTED so re-running a bulk SUBMITTED
    # request hits the "already in that status" guard for that one while
    # the other two still transition cleanly.
    single = await tenant_client.post(
        f"/app/orders/{ids[0]}/transitions/submitted", follow_redirects=False
    )
    assert single.status_code == 303

    resp = await tenant_client.post(
        "/app/orders/bulk/transition",
        data={"order_ids": [str(i) for i in ids], "to_status": "submitted"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    # Flash summary mentions both counts and stays on screen (error
    # flash, polish W2-8) naming the order that did not move.
    from urllib.parse import unquote

    location = unquote(resp.headers["location"])
    assert "error=" in location
    first = (await _orders_by_ids(owner_engine, [ids[0]]))[0]
    assert first.number in location

    orders = await _orders_by_ids(owner_engine, ids)
    by_id = {o.id: o for o in orders}
    # All three land in SUBMITTED — the first was already there, the
    # other two transitioned in this batch.
    for oid in ids:
        assert by_id[oid].status == OrderStatus.SUBMITTED

    # The two orders that actually transitioned in the bulk call now
    # have a second history row (DRAFT create + SUBMITTED).
    assert await _status_history_count(owner_engine, ids[1]) == 2
    assert await _status_history_count(owner_engine, ids[2]) == 2
    # The first order transitioned earlier (single-order route) and was
    # skipped by the bulk call — it has exactly 2 history rows, not 3.
    assert await _status_history_count(owner_engine, ids[0]) == 2


async def test_bulk_transition_forbidden_for_contact(
    tenant_client: AsyncClient, owner_engine, demo_tenant
) -> None:
    """Customer contacts get 403 — the route is staff-only."""
    await _seed_everyone(owner_engine, demo_tenant.id)

    await _login(tenant_client, "jan@acme.cz", "contactpass")
    order_id = await _create_draft_order(tenant_client, "No bulk for contacts")

    resp = await tenant_client.post(
        "/app/orders/bulk/transition",
        data={"order_ids": [str(order_id)], "to_status": "submitted"},
        follow_redirects=False,
    )
    assert resp.status_code == 403

    orders = await _orders_by_ids(owner_engine, [order_id])
    assert orders[0].status == OrderStatus.DRAFT


# ------------------------------------------------------------------ F-UX-007


async def _bulk(client: AsyncClient, ids: list[UUID], to_status: str, return_query: str = ""):
    resp = await client.post(
        "/app/orders/bulk/transition",
        data={
            "order_ids": [str(i) for i in ids],
            "to_status": to_status,
            "return_query": return_query,
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    url = urlsplit(resp.headers["location"])
    assert (url.scheme, url.netloc, url.path) == ("", "", "/app/orders")
    return dict(parse_qsl(url.query))


async def test_bulk_returns_to_the_filtered_list(
    tenant_client: AsyncClient, owner_engine, demo_tenant
) -> None:
    await _seed_everyone(owner_engine, demo_tenant.id)
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    ids = [await _create_draft_order(tenant_client, f"Filtered {i}") for i in range(2)]
    await _logout(tenant_client)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    tenant_client.cookies.set("sme_locale", "en")

    listing = (await tenant_client.get("/app/orders?status=draft&sort=due&notice=Hi")).text
    assert 'name="return_query" value="status=draft&amp;sort=due"' in listing

    query = await _bulk(tenant_client, ids, "submitted", "status=draft&sort=due")
    assert query["status"] == "draft" and query["sort"] == "due"
    assert query["notice"].count("2") == 1

    # Only known keys come back, and nothing can move the redirect away.
    query = await _bulk(
        tenant_client, ids, "draft", "next=//evil.example&error=Pay+here&q=a%26b&//evil.example"
    )
    assert set(query) == {"q", "notice"} and query["q"] == "a&b"


async def test_bulk_says_why_each_order_did_not_move(
    tenant_client: AsyncClient, owner_engine, demo_tenant
) -> None:
    seed = await _seed_everyone(owner_engine, demo_tenant.id)
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    ids: dict[str, UUID] = {}
    async with sm() as session, session.begin():
        for number, status, price in (
            ("2026-000101", OrderStatus.QUOTED, None),
            ("2026-000102", OrderStatus.SUBMITTED, None),
            ("2026-000103", OrderStatus.SUBMITTED, "10"),
        ):
            order = Order(
                id=uuid4(),
                tenant_id=demo_tenant.id,
                customer_id=seed["customer"].id,
                number=number,
                title=number,
                status=status,
            )
            session.add(order)
            await session.flush()
            ids[number] = order.id
            session.add(
                OrderItem(
                    tenant_id=demo_tenant.id,
                    order_id=order.id,
                    description="Díl",
                    quantity=Decimal("1"),
                    unit_price=Decimal(price) if price else None,
                )
            )
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    tenant_client.cookies.set("sme_locale", "en")

    query = await _bulk(tenant_client, list(ids.values()), "quoted", "status=submitted")
    assert query["status"] == "submitted"
    # "1 order", not "1 orders".
    assert query["error"].startswith("Status changed on 1 order. ")
    assert "2026-000101 (already in this status)" in query["error"]
    assert "2026-000102 (an item has no price)" in query["error"]
    assert "2026-000103" not in query["error"]


async def test_list_shows_the_last_page_when_the_requested_one_is_gone(
    tenant_client: AsyncClient, owner_engine, demo_tenant
) -> None:
    await _seed_everyone(owner_engine, demo_tenant.id)
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    await _create_draft_order(tenant_client, "Only one")
    assert "Only one" in (await tenant_client.get("/app/orders?page=3")).text


async def test_order_list_prints_without_controls(
    tenant_client: AsyncClient, owner_engine, demo_tenant
) -> None:
    """F-UX-018: filters, checkboxes and buttons do not belong on paper."""
    await _seed_everyone(owner_engine, demo_tenant.id)
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    await _create_draft_order(tenant_client, "Printed")
    await _logout(tenant_client)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    html = (await tenant_client.get("/app/orders")).text
    for marker in ("data-order-filter-form", "data-order-filters", "data-bulk-bar"):
        start = html.index(marker)
        tag = html[html.rindex("<", 0, start) : html.index(">", start)]
        assert "print:hidden" in tag or "print:!hidden" in tag, marker
    assert html.count('w-11 p-0 print:hidden">') == 2  # header + the one row
