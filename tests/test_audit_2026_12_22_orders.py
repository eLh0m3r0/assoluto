"""Order-page fixes from the audit of 2026-12-22.

Per-field autosave, conflict detection, order locking, the confirmation
record, internal attachments and the upload rules. How the inputs behave
in a real browser is covered by ``test_item_autosave_browser.py``.
"""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from urllib.parse import unquote
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.attachment import OrderAttachment
from app.models.enums import AttachmentKind, OrderStatus
from app.models.order import Order, OrderItem
from tests.test_audit_2026_10_03_quote import s3_mock  # noqa: F401
from tests.test_orders_item_autosave import _create_draft_with_item, _login, _logout, _seed

postgres = pytest.mark.postgres


async def _one(owner_engine, model, **where):
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session:
        stmt = select(model).filter_by(**where)
        return (await session.execute(stmt)).scalar_one()


async def _sql(owner_engine, statement: str, **params) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(text(statement), params)


async def _move(client, order_id, *steps: str, **data) -> None:
    for step in steps:
        resp = await client.post(
            f"/app/orders/{order_id}/transitions/{step}", data=data, follow_redirects=False
        )
        assert resp.status_code == 303 and "error=" not in resp.headers["location"], step


async def _staff_order(client, owner_engine, tenant_id) -> tuple[dict, UUID, UUID]:
    seed = await _seed(owner_engine, tenant_id)
    await _login(client, "staff@4mex.cz", "staffpass")
    order_id, item_id = await _create_draft_with_item(
        client, owner_engine, customer_id=seed["acme"].id
    )
    return seed, order_id, item_id


# ------------------------------------------------------------- autosave


@postgres
async def test_each_input_saves_only_itself(tenant_client, owner_engine, demo_tenant) -> None:
    _, order_id, item_id = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    row = re.search(rf'<tr id="item-row-{item_id}".*?</tr>', page, re.S).group(0)
    assert "hx-include" not in row and "outerHTML" not in row
    for field, base in (("note", ""), ("quantity", "3"), ("unit_price", "100.00")):
        assert f'data-item-field="{field}" data-base="{base}"' in row
    assert row.count('hx-swap="none"') == 3
    assert row.count('hx-sync="closest tbody:queue all"') == 3


@postgres
async def test_stale_note_edit_keeps_a_colleagues_price(
    tenant_client, owner_engine, demo_tenant
) -> None:
    """F-UX-003: a note typed in an old tab used to put the old price back."""
    _, order_id, item_id = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    url = f"/app/orders/{order_id}/items/{item_id}/patch"
    await tenant_client.post(url, data={"unit_price": "250", "base_unit_price": "100.00"})
    resp = await tenant_client.post(url, data={"note": "nerez", "base_note": ""})
    assert resp.status_code == 200
    item = await _one(owner_engine, OrderItem, id=item_id)
    assert (item.unit_price, item.notes) == (Decimal("250.00"), "nerez")


@postgres
async def test_edit_of_a_value_changed_meanwhile_is_refused(
    tenant_client, owner_engine, demo_tenant
) -> None:
    _, order_id, item_id = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    url = f"/app/orders/{order_id}/items/{item_id}/patch"
    await tenant_client.post(url, data={"unit_price": "250", "base_unit_price": "100.00"})

    stale = await tenant_client.post(url, data={"unit_price": "90", "base_unit_price": "100.00"})
    assert stale.status_code == 409
    assert "data-row-error" in stale.text and "250.00" in stale.text
    assert "data-row-saved" not in stale.text
    assert (await _one(owner_engine, OrderItem, id=item_id)).unit_price == Decimal("250.00")

    # Having seen 250, the user may insist.
    again = await tenant_client.post(url, data={"unit_price": "90", "base_unit_price": "250.00"})
    assert again.status_code == 200
    # The same value typed by both is not a conflict.
    same = await tenant_client.post(url, data={"unit_price": "90.00", "base_unit_price": "1"})
    assert same.status_code == 200


@postgres
async def test_clearing_a_price_really_clears_it(tenant_client, owner_engine, demo_tenant) -> None:
    """F-UX-004: it said "Saved" and kept the old price."""
    _, order_id, item_id = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    url = f"/app/orders/{order_id}/items/{item_id}/patch"
    resp = await tenant_client.post(url, data={"unit_price": "", "base_unit_price": "100.00"})
    assert resp.status_code == 200 and "data-row-saved" in resp.text
    item = await _one(owner_engine, OrderItem, id=item_id)
    assert item.unit_price is None and item.line_total is None
    assert (await _one(owner_engine, Order, id=order_id)).quoted_total is None

    # An emptied quantity is an error, not a silent "Saved".
    blank = await tenant_client.post(url, data={"quantity": "", "base_quantity": "3"})
    assert "data-row-error" in blank.text and "data-row-saved" not in blank.text


@postgres
async def test_total_card_refreshes_from_an_unpriced_page(
    tenant_client, owner_engine, demo_tenant
) -> None:
    """F-BE-003: "" (rendered unpriced) reached the route as None."""
    _, order_id, item_id = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    url = f"/app/orders/{order_id}/items/{item_id}/patch"
    await tenant_client.post(url, data={"unit_price": ""})
    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    assert 'data-expected-total=""' in page
    resp = await tenant_client.post(url, data={"unit_price": "50", "page_expected_total": ""})
    assert 'data-expected-total="150.00"' in resp.text
    assert "data-stale-total" not in resp.text


@postgres
async def test_page_from_before_the_release_is_reloaded(
    tenant_client, owner_engine, demo_tenant
) -> None:
    _, order_id, item_id = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    url = f"/app/orders/{order_id}/items/{item_id}/patch"
    old = await tenant_client.post(
        url,
        data={"quantity": "4", "unit_price": "100", "note": ""},
        headers={"HX-Request": "true", "HX-Target": f"item-row-{item_id}"},
    )
    assert old.headers.get("hx-refresh") == "true"
    new = await tenant_client.post(
        url,
        data={"quantity": "5"},
        headers={"HX-Request": "true", "HX-Target": f"item-{item_id}-quantity"},
    )
    assert "hx-refresh" not in new.headers


@postgres
async def test_item_edit_waits_for_the_order_lock(tenant_client, owner_engine, demo_tenant) -> None:
    """F-BE-005: an edit racing the confirmation must see its result."""
    _, order_id, item_id = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    await _move(tenant_client, order_id, "submitted", "quoted")
    async with owner_engine.connect() as conn:
        tx = await conn.begin()
        await conn.execute(
            text("UPDATE orders SET status = 'confirmed' WHERE id = :id"), {"id": order_id}
        )
        edit = asyncio.create_task(
            tenant_client.post(
                f"/app/orders/{order_id}/items/{item_id}/patch", data={"unit_price": "1"}
            )
        )
        await asyncio.sleep(0.5)
        assert not edit.done()
        await tx.commit()
    resp = await edit
    assert resp.status_code == 409
    assert (await _one(owner_engine, OrderItem, id=item_id)).unit_price == Decimal("100.00")


# --------------------------------------------------------- confirmation


@postgres
async def test_staff_cannot_confirm_a_price_the_page_did_not_show(
    tenant_client, owner_engine, demo_tenant
) -> None:
    """F-BE-004: the empty total of an unpriced page skipped the check."""
    _, order_id, _ = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    await _move(tenant_client, order_id, "submitted")
    resp = await tenant_client.post(
        f"/app/orders/{order_id}/transitions/confirmed",
        data={"expected_total": ""},
        follow_redirects=False,
    )
    assert "error=" in resp.headers["location"]
    order = await _one(owner_engine, Order, id=order_id)
    assert order.status == OrderStatus.SUBMITTED and order.confirmed_total is None


@postgres
async def test_order_shows_who_confirmed_it(tenant_client, owner_engine, demo_tenant) -> None:
    seed, order_id, _ = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    await _move(tenant_client, order_id, "submitted", "quoted")
    await _logout(tenant_client)
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    await _move(tenant_client, order_id, "confirmed", expected_total="300.00")
    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    by = re.search(r"data-confirmed-by>(.*?)</div>", page, re.S).group(1)
    assert "zákazník" in by and "Jan Novák" in by
    # The client is not told which colleague at the supplier did a step.
    actors = re.findall(r"data-history-actor>(.*?)</span>", page, re.S)
    assert any("Jan Novák" in a for a in actors)
    assert not any("Staff User" in a for a in actors)

    # A confirmation made by the supplier says so, to the client as well.
    await _sql(
        owner_engine,
        "UPDATE orders SET confirmed_by_contact_id = NULL, confirmed_by_user_id = :u WHERE id = :o",
        u=seed["staff"].id,
        o=order_id,
    )
    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    by = re.search(r"data-confirmed-by>(.*?)</div>", page, re.S).group(1)
    assert "dodavatel" in by and "Staff User" in by


@postgres
async def test_price_note_is_frozen_at_confirmation(
    tenant_client, owner_engine, demo_tenant
) -> None:
    _, order_id, _ = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    note = "UPDATE tenants SET settings = jsonb_build_object('price_note', CAST(:n AS text))"
    await _sql(owner_engine, note, n="Ceny jsou bez DPH.")
    await _move(tenant_client, order_id, "submitted", "quoted")
    await _move(tenant_client, order_id, "confirmed", expected_total="300.00")
    await _sql(owner_engine, note, n="Ceny jsou včetně DPH.")
    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    assert "Ceny jsou bez DPH." in page and "včetně DPH" not in page
    # Back on offer, today's terms apply again.
    await _move(tenant_client, order_id, "quoted")
    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    assert "Ceny jsou včetně DPH." in page and "bez DPH" not in page


@postgres
async def test_confirming_under_a_changed_price_note_is_refused(
    tenant_client, owner_engine, demo_tenant
) -> None:
    _, order_id, _ = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    note = "UPDATE tenants SET settings = jsonb_build_object('price_note', CAST(:n AS text))"
    await _sql(owner_engine, note, n="Ceny jsou bez DPH.")
    await _move(tenant_client, order_id, "submitted", "quoted")
    await _logout(tenant_client)
    await _login(tenant_client, "jan@acme.cz", "contactpass")

    async def form() -> dict:
        page = (await tenant_client.get(f"/app/orders/{order_id}")).text
        seen = re.search(r'name="price_note_seen" value="(\w+)"', page).group(1)
        return {"expected_total": "300.00", "price_note_seen": seen}

    stale = await form()
    await _sql(owner_engine, note, n="Ceny jsou včetně DPH.")
    url = f"/app/orders/{order_id}/transitions/confirmed"
    resp = await tenant_client.post(url, data=stale, follow_redirects=False)
    assert "error=" in resp.headers["location"]
    assert (await _one(owner_engine, Order, id=order_id)).status == OrderStatus.QUOTED
    await _move(tenant_client, order_id, "confirmed", **(await form()))


@postgres
async def test_stepping_back_from_production_keeps_the_customers_confirmation(
    tenant_client, owner_engine, demo_tenant
) -> None:
    seed, order_id, _ = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    await _move(tenant_client, order_id, "submitted", "quoted")
    await _logout(tenant_client)
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    await _move(tenant_client, order_id, "confirmed", expected_total="300.00")
    before = await _one(owner_engine, Order, id=order_id)
    assert before.confirmed_by_contact_id is not None and before.confirmed_price_basis == "net"
    await _logout(tenant_client)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    await _move(tenant_client, order_id, "in_production")
    await _move(tenant_client, order_id, "confirmed", expected_total="300.00")
    after = await _one(owner_engine, Order, id=order_id)
    assert after.confirmed_by_contact_id == before.confirmed_by_contact_id
    assert after.confirmed_at == before.confirmed_at and after.confirmed_by_user_id is None
    # A new quote is a new agreement.
    await _move(tenant_client, order_id, "quoted")
    await _move(tenant_client, order_id, "confirmed", expected_total="300.00")
    assert (await _one(owner_engine, Order, id=order_id)).confirmed_by_user_id == seed["staff"].id


@postgres
async def test_item_save_does_not_wait_for_a_running_upload(
    tenant_client, owner_engine, demo_tenant
) -> None:
    _, order_id, item_id = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    async with owner_engine.connect() as conn:
        tx = await conn.begin()
        # What the foreign key of an uncommitted attachment row holds.
        await conn.execute(
            text("SELECT 1 FROM orders WHERE id = :o FOR KEY SHARE"), {"o": order_id}
        )
        async with asyncio.timeout(5):
            resp = await tenant_client.post(
                f"/app/orders/{order_id}/items/{item_id}/patch", data={"unit_price": "5"}
            )
        await tx.rollback()
    assert resp.status_code == 200


@postgres
async def test_customer_sees_prices_only_once_the_quote_is_sent(
    tenant_client, owner_engine, demo_tenant
) -> None:
    """F-LIVE-006: page, list, CSV, PDF and autosave answers."""
    import shutil
    import subprocess

    _, order_id, item_id = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    patch = f"/app/orders/{order_id}/items/{item_id}/patch"
    assert (await tenant_client.post(patch, data={"unit_price": "7777.77"})).status_code == 200
    staff_page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    assert "data-prices-visible-hint" in staff_page and "7777.77" in staff_page

    has_pdftotext = shutil.which("pdftotext") is not None

    async def customer_view() -> str:
        """Everything a customer can open, digits only, as one string."""
        await _logout(tenant_client)
        await _login(tenant_client, "jan@acme.cz", "contactpass")
        texts = [
            (await tenant_client.get(url)).text
            for url in (f"/app/orders/{order_id}", "/app/orders", "/app/orders.csv", "/app")
        ]
        pdf = await tenant_client.get(f"/app/orders/{order_id}.pdf")
        assert pdf.status_code == 200
        if has_pdftotext:
            cmd = ["pdftotext", "-layout", "-", "-"]
            texts.append(
                subprocess.run(
                    cmd, input=pdf.content, capture_output=True, check=True
                ).stdout.decode()
            )
        return "|".join(re.sub(r"[\s\xa0.,]", "", part) for part in texts)

    async def as_staff(*path: str) -> None:
        await _logout(tenant_client)
        await _login(tenant_client, "staff@4mex.cz", "staffpass")
        await _move(tenant_client, order_id, *path)

    # The supplier's own draft: nothing, not even through an item save.
    seen = await customer_view()
    assert "777777" not in seen and "data-price-pending" in seen
    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    assert 'name="unit_price"' not in page
    saved = await tenant_client.post(patch, data={"quantity": "3", "page_expected_total": ""})
    assert saved.status_code == 200
    assert "7777" not in saved.text and "23333" not in saved.text.replace("\xa0", "")
    assert (await tenant_client.post(patch, data={"unit_price": "1"})).status_code == 403
    # Item and order total as the supplier now has them.
    amounts = ("777777", "2333331")

    await as_staff("submitted")
    seen = await customer_view()
    assert not any(a in seen for a in amounts) and "data-price-pending" in seen

    await as_staff("quoted")
    parts = (await customer_view()).split("|")
    assert (
        all(a in "|".join(parts) for a in amounts)
        and "2333331" in parts[-1 if has_pdftotext else 2]
    )

    # Taken back for rework: hidden again, also after a cancellation.
    await as_staff("submitted")
    seen = await customer_view()
    assert not any(a in seen for a in amounts)
    await as_staff("cancelled")
    seen = await customer_view()
    assert not any(a in seen for a in amounts)


@postgres
async def test_customer_keeps_seeing_prices_in_their_own_draft(
    tenant_client, owner_engine, demo_tenant
) -> None:
    await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    resp = await tenant_client.post(
        "/app/orders", data={"title": "Vlastní"}, follow_redirects=False
    )
    order_url = resp.headers["location"].split("?", 1)[0]
    item = {"description": "Díl", "quantity": "1", "unit": "ks", "unit_price": "54.50"}
    await tenant_client.post(f"{order_url}/items", data=item)
    page = (await tenant_client.get(order_url)).text
    assert 'value="54.50"' in page and "data-price-pending" not in page


def test_pdf_names_who_confirmed_and_the_agreed_note() -> None:
    import shutil
    import subprocess

    from app.models.tenant import Tenant
    from app.services.pdf_service import render_order_pdf

    if shutil.which("pdftotext") is None:
        pytest.skip("poppler-utils not installed")
    tenant = Tenant(
        id=uuid4(),
        slug="x",
        name="T",
        billing_email="b@b.cz",
        storage_prefix="t/",
        settings={"price_note": "Dnešní text"},
    )
    now = datetime.now(UTC)
    order = Order(
        id=uuid4(),
        tenant_id=tenant.id,
        number="2026-000001",
        title="t",
        status=OrderStatus.CONFIRMED,
        quoted_total=Decimal("10"),
        confirmed_total=Decimal("10"),
        confirmed_at=now,
        confirmed_price_note="Tehdejší text",
        currency="CZK",
    )
    order.created_at = now
    pdf = render_order_pdf(order, [], None, tenant, confirmed_by="Potvrdil: Jan <Novák>")
    out = subprocess.run(
        ["pdftotext", "-layout", "-", "-"], input=pdf, capture_output=True, check=True
    ).stdout.decode()
    assert "Potvrdil: Jan <Novák>" in out
    assert "Tehdejší text" in out and "Dnešní text" not in out


# --------------------------------------------------------- attachments


def _upload(client, order_id, *, name="foto.png", ct="image/png", data=b"\x89PNG", **form):
    return client.post(
        f"/app/orders/{order_id}/attachments",
        data=form,
        files={"file": (name, data, ct)},
        headers={"accept": "text/html"},
        follow_redirects=False,
    )


@postgres
@pytest.mark.parametrize("status", [s for s in OrderStatus if s != OrderStatus.DRAFT])
async def test_contact_upload_is_refused_after_draft(
    tenant_client,
    owner_engine,
    demo_tenant,
    s3_mock,  # noqa: F811
    status,
) -> None:
    """F-SEC-001: only the form was hidden, the route took the file."""
    _, order_id, _ = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    await _sql(
        owner_engine, "UPDATE orders SET status = :s WHERE id = :o", s=status.value, o=order_id
    )
    staff = await _upload(tenant_client, order_id)
    refused = status == OrderStatus.CANCELLED
    assert ("error=" in staff.headers["location"]) is refused
    await _logout(tenant_client)
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    resp = await _upload(tenant_client, order_id, name="vykres.pdf", ct="application/pdf")
    assert resp.status_code == 303 and "error=" in resp.headers["location"]
    sm = async_sessionmaker(owner_engine)
    async with sm() as session:
        rows = (await session.execute(select(OrderAttachment.filename))).scalars().all()
    assert "vykres.pdf" not in rows


@postgres
async def test_internal_file_stays_with_the_supplier(
    tenant_client,
    owner_engine,
    demo_tenant,
    s3_mock,  # noqa: F811
) -> None:
    """F-BIZ-003: not listed, not served, not announced, not in the feed."""
    _, order_id, _ = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    await _move(tenant_client, order_id, "in_production")
    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    assert re.search(r'name="is_internal" value="1" class="mt-1" checked', page)

    outbox = tenant_client._transport.app.state.email_sender.outbox
    outbox.clear()
    resp = await _upload(tenant_client, order_id, name="zmetek.png", is_internal="1")
    assert resp.status_code == 303 and "error=" not in resp.headers["location"]
    assert outbox == []
    secret = await _one(owner_engine, OrderAttachment, filename="zmetek.png")
    assert secret.is_internal
    await _sql(owner_engine, "UPDATE order_attachments SET thumbnail_key = storage_key")
    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    assert "zmetek.png" in page and "data-internal-file" in page

    await _upload(tenant_client, order_id, name="hotovo.png")
    assert [m for m in outbox if "hotovo.png" in m.text]

    await _logout(tenant_client)
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    assert "hotovo.png" in page and "zmetek.png" not in page
    for tail in ("download", "thumbnail"):
        got = await tenant_client.get(f"/app/attachments/{secret.id}/{tail}")
        assert got.status_code == 404, tail
    gone = await tenant_client.post(f"/app/attachments/{secret.id}/delete")
    assert gone.status_code == 404

    await _logout(tenant_client)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    await tenant_client.post(f"/app/attachments/{secret.id}/delete")
    await _logout(tenant_client)
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    for url in ("/app", f"/app/orders/{order_id}"):
        assert "zmetek" not in (await tenant_client.get(url)).text


@postgres
async def test_contact_cannot_mark_a_file_internal(
    tenant_client,
    owner_engine,
    demo_tenant,
    s3_mock,  # noqa: F811
) -> None:
    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    order_id, _ = await _create_draft_with_item(
        tenant_client, owner_engine, customer_id=seed["acme"].id
    )
    await _upload(tenant_client, order_id, name="a.png", is_internal="1")
    assert not (await _one(owner_engine, OrderAttachment, filename="a.png")).is_internal


@postgres
async def test_attachment_list_names_author_and_late_files(
    tenant_client,
    owner_engine,
    demo_tenant,
    s3_mock,  # noqa: F811
) -> None:
    _, order_id, _ = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    await _upload(tenant_client, order_id, name="pred.png")
    await _move(tenant_client, order_id, "submitted", "quoted")
    await _move(tenant_client, order_id, "confirmed", expected_total="300.00")
    await _sql(
        owner_engine,
        "UPDATE orders SET confirmed_at = :t",
        t=datetime.now(UTC) - timedelta(seconds=1),
    )
    await _sql(
        owner_engine,
        "UPDATE order_attachments SET created_at = :t",
        t=datetime.now(UTC) - timedelta(hours=1),
    )
    await _upload(tenant_client, order_id, name="po.png")
    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    metas = re.findall(r"data-attachment-meta>(.*?)</div>", page, re.S)
    assert len(metas) == 2 and all("Staff User" in m for m in metas)
    assert ["data-after-confirmation" in m for m in metas] == [False, True]


@postgres
async def test_file_cannot_be_tied_to_an_item_of_another_order(
    tenant_client,
    owner_engine,
    demo_tenant,
    s3_mock,  # noqa: F811
) -> None:
    seed, order_id, _ = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    _, foreign_item = await _create_draft_with_item_in_new_order(
        tenant_client, owner_engine, seed["other"].id
    )
    resp = await _upload(tenant_client, order_id, order_item_id=str(foreign_item))
    assert "error=" in resp.headers["location"]


async def _create_draft_with_item_in_new_order(client, owner_engine, customer_id):
    return await _create_draft_with_item(client, owner_engine, customer_id=customer_id)


@pytest.mark.parametrize(
    ("name", "declared", "allowed"),
    [
        # Same answer whichever browser sends it (F-BIZ-009).
        ("IMG_1.heic", "image/heic", True),
        ("IMG_1.HEIC", "", True),
        ("sken.tiff", "image/tiff", True),
        ("kusovnik.csv", "application/vnd.ms-excel", True),
        ("poznamka.txt", "text/plain", True),
        ("dil.SLDPRT", "application/octet-stream", True),
        ("www.firma.com nabidka.pdf", "application/pdf", True),
        ("v.rar", "application/vnd.rar", False),
        ("v.rar", "application/octet-stream", False),
        ("v.7z", "application/octet-stream", False),
        # What the block list missed (F-LIVE-005).
        ("stary.xls", "application/octet-stream", False),
        ("stary.doc", "application/msword", False),
        ("a.wsc", "application/octet-stream", False),
        ("a.command", "application/octet-stream", False),
        ("a.apk", "application/octet-stream", False),
        ("a.rtf", "application/octet-stream", False),
        ("a.exe\u00a0", "application/octet-stream", False),
        ("a.exe\u200b", "application/octet-stream", False),
        ("a.pdf\u202egpj.exe", "application/pdf", False),
        ("bez-pripony", "application/octet-stream", False),
        ("bez-pripony", "image/jpeg", True),
    ],
)
def test_upload_rules_follow_the_extension(name, declared, allowed) -> None:
    from app.services.attachment_service import is_allowed_upload

    assert is_allowed_upload(declared, name) is allowed


def test_invisible_characters_never_reach_the_stored_name() -> None:
    from app.services.attachment_service import stored_filename

    assert stored_filename("a\u202eb\u200b\r\n.pdf") == "ab.pdf"


def test_cad_files_are_drawings_whatever_the_browser_says() -> None:
    """F-BE-010."""
    from app.services.attachment_service import _detect_kind, stored_content_type

    for declared, name, kind in (
        ("image/vnd.dxf", "a.dxf", AttachmentKind.DRAWING),
        ("image/svg+xml", "evil.stl", AttachmentKind.DRAWING),
        ("image/heic", "a.heic", AttachmentKind.PHOTO),
        ("", "a.xlsx", AttachmentKind.DOCUMENT),
        ("", "a.zip", AttachmentKind.OTHER),
    ):
        assert _detect_kind(stored_content_type(declared, name), name) is kind, name


# ---------------------------------------------------------- thumbnails


@pytest.mark.parametrize("fmt", ["TIFF", "BMP", "GIF", "ICO", "PPM", "JPEG2000", "SGI", "PCX"])
def test_disguised_formats_are_not_decoded(fmt) -> None:
    """F-LIVE-001: Pillow picks a decoder by content, not by our label."""
    from PIL import Image

    from app.tasks.thumbnail_tasks import _render_thumbnail

    buf = BytesIO()
    try:
        Image.new("RGB", (32, 32), "red").save(buf, format=fmt)
    except (KeyError, OSError):
        pytest.skip(f"{fmt} encoder not available here")
    assert _render_thumbnail(buf.getvalue(), "image/png") is None


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
def test_supported_images_still_get_a_preview(fmt) -> None:
    from PIL import Image

    from app.tasks.thumbnail_tasks import _render_thumbnail

    buf = BytesIO()
    Image.new("RGB", (900, 300), "red").save(buf, format=fmt)
    out = _render_thumbnail(buf.getvalue(), f"image/{fmt.lower()}")
    assert out is not None and Image.open(BytesIO(out)).size == (400, 133)


@postgres
async def test_upload_error_text_is_readable(
    tenant_client,
    owner_engine,
    demo_tenant,
    s3_mock,  # noqa: F811
) -> None:
    _, order_id, _ = await _staff_order(tenant_client, owner_engine, demo_tenant.id)
    resp = await _upload(tenant_client, order_id, name="a.xls", ct="application/vnd.ms-excel")
    assert "XLSX" in unquote(resp.headers["location"])
