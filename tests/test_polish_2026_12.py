"""Polish round 2026-12-12 — regression tests for the fixes in
``docs/audit-runs/2026-12-12-polish/PLAN.md``.

Each test names the plan item it pins (W1-x / W2-x).
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.customer import Customer
from tests.test_audit_2026_10_03_workflow import _new_order, _order
from tests.test_orders_item_autosave import _login, _seed

pytestmark = pytest.mark.postgres


async def _archive(owner_engine, customer_id) -> None:
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session, session.begin():
        customer = await session.get(Customer, customer_id)
        customer.is_active = False


# ------------------------------------------------------------------ W1-1


async def test_edit_form_keeps_an_archived_customer_selected(
    tenant_client, owner_engine, demo_tenant
) -> None:
    """Editing only the date of an archived customer's order must not
    silently move the order to the first active customer."""
    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id = await _new_order(tenant_client, seed["acme"].id)
    await _archive(owner_engine, seed["acme"].id)

    page = await tenant_client.get(f"/app/orders/{order_id}/edit")
    assert page.status_code == 200
    html = page.text
    option_start = html.index(f'value="{seed["acme"].id}"')
    option_end = html.index("</option>", option_start)
    assert "selected" in html[option_start:option_end]

    # Re-posting the form as rendered keeps the owner.
    resp = await tenant_client.post(
        f"/app/orders/{order_id}/edit",
        data={"title": "Workflow", "customer_id": str(seed["acme"].id), "notes": "x"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert (await _order(owner_engine, order_id)).customer_id == seed["acme"].id


async def test_order_cannot_be_moved_to_an_archived_customer(
    tenant_client, owner_engine, demo_tenant
) -> None:
    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id = await _new_order(tenant_client, seed["acme"].id)
    await _archive(owner_engine, seed["other"].id)

    resp = await tenant_client.post(
        f"/app/orders/{order_id}/edit",
        data={"title": "Workflow", "customer_id": str(seed["other"].id)},
        follow_redirects=False,
    )
    assert resp.status_code == 400
    assert (await _order(owner_engine, order_id)).customer_id == seed["acme"].id


# ------------------------------------------------------------- W1-2/W1-3


async def test_autosave_refreshes_the_total_card_out_of_band(
    tenant_client, owner_engine, demo_tenant
) -> None:
    """After a price edit the header total and ``expected_total`` follow
    the edit, so confirming right away does not trip LOGIC-2."""
    import re

    from tests.test_orders_item_autosave import _create_draft_with_item

    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id, item_id = await _create_draft_with_item(
        tenant_client, owner_engine, customer_id=seed["acme"].id
    )
    for step in ("submitted", "quoted"):
        r = await tenant_client.post(
            f"/app/orders/{order_id}/transitions/{step}", follow_redirects=False
        )
        assert r.status_code == 303

    detail = await tenant_client.get(f"/app/orders/{order_id}")
    assert 'data-save-failed="' in detail.text
    assert 'id="order-total-card"' in detail.text

    page_total = re.search(r'data-expected-total="([^"]*)"', detail.text).group(1)
    assert page_total == "300.00"
    resp = await tenant_client.post(
        f"/app/orders/{order_id}/items/{item_id}/patch",
        data={"quantity": "3", "unit_price": "150", "note": "", "page_expected_total": page_total},
    )
    assert resp.status_code == 200
    assert 'id="order-total-card" hx-swap-oob="true"' in resp.text
    match = re.search(r'data-expected-total="([^"]*)"', resp.text)
    assert match and match.group(1) == "450.00"

    # Confirming with the refreshed value succeeds.
    confirm = await tenant_client.post(
        f"/app/orders/{order_id}/transitions/confirmed",
        data={"expected_total": match.group(1)},
        follow_redirects=False,
    )
    assert confirm.status_code == 303
    assert "error=" not in confirm.headers["location"]
    assert (await _order(owner_engine, order_id)).status.value == "confirmed"


async def test_rejected_autosave_does_not_carry_the_total_card(
    tenant_client, owner_engine, demo_tenant
) -> None:
    from tests.test_orders_item_autosave import _create_draft_with_item

    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id, item_id = await _create_draft_with_item(
        tenant_client, owner_engine, customer_id=seed["acme"].id
    )
    for step in ("submitted", "quoted", "confirmed"):
        await tenant_client.post(
            f"/app/orders/{order_id}/transitions/{step}", follow_redirects=False
        )
    resp = await tenant_client.post(
        f"/app/orders/{order_id}/items/{item_id}/patch",
        # In sync with the page, so only the rejection keeps the card out.
        data={"quantity": "9", "unit_price": "1", "note": "", "page_expected_total": "300.00"},
    )
    assert resp.status_code == 409
    assert "order-total-card" not in resp.text
    assert "data-stale-total" not in resp.text


# ------------------------------------------------------------------ W1-4


async def test_overlong_title_is_a_form_error_not_a_crash(
    tenant_client, owner_engine, demo_tenant
) -> None:
    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    resp = await tenant_client.post(
        "/app/orders",
        data={"title": "x" * 256, "customer_id": str(seed["acme"].id)},
        follow_redirects=False,
    )
    assert resp.status_code in (200, 400)
    assert "x" * 256 in resp.text  # the typed value survives the re-render
    ok = await tenant_client.post(
        "/app/orders",
        data={"title": "y" * 255, "customer_id": str(seed["acme"].id)},
        follow_redirects=False,
    )
    assert ok.status_code == 303


async def test_overlong_item_description_redirects_with_an_error(
    tenant_client, owner_engine, demo_tenant
) -> None:
    from urllib.parse import unquote

    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id = await _new_order(tenant_client, seed["acme"].id)
    resp = await tenant_client.post(
        f"/app/orders/{order_id}/items",
        data={"description": "d" * 2001, "quantity": "1"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "error=" in unquote(resp.headers["location"])
    ok = await tenant_client.post(
        f"/app/orders/{order_id}/items",
        data={"description": "d" * 2000, "quantity": "1"},
        follow_redirects=False,
    )
    assert ok.status_code == 303
    assert "error=" not in ok.headers["location"]


# ------------------------------------------------------------- W1-6/W2-7


async def test_csv_export_respects_the_work_queue(tenant_client, owner_engine, demo_tenant) -> None:
    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    waiting = await _new_order(tenant_client, seed["acme"].id, title="Waiting")
    await _new_order(tenant_client, seed["other"].id, title="Draft only")
    await tenant_client.post(f"/app/orders/{waiting}/transitions/submitted", follow_redirects=False)

    full = await tenant_client.get("/app/orders.csv")
    queued = await tenant_client.get("/app/orders.csv?queue=awaiting_quote")
    assert full.status_code == queued.status_code == 200
    assert len(full.text.strip().splitlines()) == 3  # header + 2
    lines = queued.text.strip().splitlines()
    assert len(lines) == 2  # header + the submitted one
    assert "ACME" in lines[1]


# ------------------------------------------------------------------ W1-7


async def test_expired_session_post_returns_to_the_form_page(
    tenant_client, owner_engine, demo_tenant
) -> None:
    from urllib.parse import parse_qs, urlsplit
    from uuid import uuid4

    order_id = uuid4()
    resp = await tenant_client.post(
        f"/app/orders/{order_id}/comments",
        data={"body": "Hello"},
        headers={
            "accept": "text/html",
            "referer": f"http://4mex.localhost/app/orders/{order_id}",
            "host": "4mex.localhost",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    loc = urlsplit(resp.headers["location"])
    assert loc.path == "/auth/login"
    qs = parse_qs(loc.query)
    assert qs["notice"] == ["session_expired"]
    assert qs["next"] == [f"/app/orders/{order_id}"]

    page = await tenant_client.get(resp.headers["location"])
    assert page.status_code == 200


async def test_expired_session_post_ignores_a_foreign_referer(tenant_client) -> None:
    from urllib.parse import parse_qs, urlsplit
    from uuid import uuid4

    resp = await tenant_client.post(
        f"/app/orders/{uuid4()}/comments",
        data={"body": "Hello"},
        headers={"accept": "text/html", "referer": "https://evil.example.com/app/orders"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "next" not in parse_qs(urlsplit(resp.headers["location"]).query)


# ------------------------------------------------------------------ W2-2


def _unpriced_pdf_text(*, priced: bool) -> str:
    import shutil
    import subprocess
    from datetime import UTC, datetime
    from decimal import Decimal
    from uuid import uuid4

    from app.models.enums import OrderStatus
    from app.models.order import Order, OrderItem
    from app.models.tenant import Tenant
    from app.services.pdf_service import render_order_pdf

    if shutil.which("pdftotext") is None:
        pytest.skip("poppler-utils not installed")
    tenant_id = uuid4()
    tenant = Tenant(id=tenant_id, slug="x", name="T", billing_email="b@b.cz", storage_prefix="t/")
    order = Order(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=None,
        number="2026-000001",
        title="t",
        status=OrderStatus.SUBMITTED,
        quoted_total=None,
        currency="CZK",
    )
    order.created_at = datetime.now(UTC)
    order.submitted_at = None
    order.promised_delivery_at = None
    items = [
        OrderItem(
            id=uuid4(),
            tenant_id=tenant_id,
            order_id=order.id,
            position=0,
            description="Bez ceny",
            quantity=Decimal("2"),
            unit="ks",
            unit_price=None,
            line_total=None,
        )
    ]
    if priced:
        items.append(
            OrderItem(
                id=uuid4(),
                tenant_id=tenant_id,
                order_id=order.id,
                position=1,
                description="S cenou",
                quantity=Decimal("1"),
                unit="ks",
                unit_price=Decimal("100"),
                line_total=Decimal("100"),
            )
        )
    pdf = render_order_pdf(order, items, None, tenant, locale="cs")
    return subprocess.run(
        ["pdftotext", "-layout", "-", "-"], input=pdf, capture_output=True, check=True
    ).stdout.decode()


def test_pdf_without_any_price_prints_no_zero_subtotal() -> None:
    text = _unpriced_pdf_text(priced=False)
    assert "0,00" not in text
    subtotal_line = next(line for line in text.splitlines() if "Mezisoučet" in line)
    assert subtotal_line.rstrip().endswith("—"), subtotal_line


def test_pdf_with_some_prices_flags_the_missing_ones() -> None:
    text = _unpriced_pdf_text(priced=True)
    assert "100,00" in text
    assert "Některé položky zatím nemají cenu" in text or "no price" in text


# ------------------------------------------------------------------ W2-1


async def test_price_note_is_shown_where_the_customer_confirms(
    tenant_client, owner_engine, demo_tenant
) -> None:
    from tests.test_orders_item_autosave import _create_draft_with_item, _logout

    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    r = await tenant_client.post(
        "/app/admin/tenant-settings",
        data={
            "default_locale": "cs",
            "timezone": "Europe/Prague",
            "price_note": "Ceny jsou bez DPH.",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    order_id, _item = await _create_draft_with_item(
        tenant_client, owner_engine, customer_id=seed["acme"].id
    )
    for step in ("submitted", "quoted"):
        await tenant_client.post(
            f"/app/orders/{order_id}/transitions/{step}", follow_redirects=False
        )
    await _logout(tenant_client)
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    assert "data-price-note" in page
    assert page.count("Ceny jsou bez DPH.") == 2  # total card + confirm sentence


# ------------------------------------------------------------------ W2-9


async def test_order_again_for_an_archived_client_explains_itself(
    tenant_client, owner_engine, demo_tenant
) -> None:
    from urllib.parse import unquote

    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id = await _new_order(tenant_client, seed["acme"].id)
    await _archive(owner_engine, seed["acme"].id)

    page = (await tenant_client.get(f"/app/orders/{order_id}")).text
    assert f'action="/app/orders/{order_id}/duplicate"' not in page
    assert 'aria-disabled="true"' in page

    resp = await tenant_client.post(f"/app/orders/{order_id}/duplicate", follow_redirects=False)
    assert resp.status_code == 303
    assert "error=" in unquote(resp.headers["location"])
    async with owner_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM orders")) == 1


# ------------------------------------------------------------------ W2-13


async def test_signup_focuses_the_first_invalid_field(settings, wipe_db) -> None:
    import re

    from httpx import ASGITransport

    from app.email.sender import CaptureSender
    from app.main import create_app
    from app.platform.deps import reset_platform_engine
    from tests.conftest import CsrfAwareClient

    settings.feature_platform = True
    reset_platform_engine()
    app = create_app(settings)
    app.state.email_sender = CaptureSender()
    async with CsrfAwareClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        blank = (await client.get("/platform/signup")).text
        assert re.search(r'id="company_name"[^>]*autofocus', blank)

        resp = await client.post(
            "/platform/signup",
            data={
                "company_name": "Firma s.r.o.",
                "slug": "firma-polish",
                "owner_email": "owner@firma-polish.cz",
                "owner_full_name": "Owner",
                "password": "short",
                "terms_accepted": "1",
            },
            follow_redirects=False,
        )
        assert resp.status_code in (200, 400, 422)
        html = resp.text
        assert 'id="password-error"' in html
        assert re.search(r'id="password"[^>]*autofocus', html)
        assert not re.search(r'id="company_name"[^>]*autofocus', html)
        assert 'aria-invalid="true"' in html
    reset_platform_engine()


async def test_autosave_does_not_absorb_someone_elses_repricing(
    tenant_client, owner_engine, demo_tenant
) -> None:
    """Page rendered at 300; a colleague reprices to 600 in another tab;
    this page then saves a note. The total card must NOT refresh — the
    stale page's confirm still has to fail LOGIC-2 (Fable PLAN_REVIEW #2)."""
    from tests.test_orders_item_autosave import _create_draft_with_item

    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id, item_id = await _create_draft_with_item(
        tenant_client, owner_engine, customer_id=seed["acme"].id
    )
    for step in ("submitted", "quoted"):
        await tenant_client.post(
            f"/app/orders/{order_id}/transitions/{step}", follow_redirects=False
        )
    stale_page_total = "300.00"
    # Colleague (same API, no page total → no OOB) reprices.
    other = await tenant_client.post(
        f"/app/orders/{order_id}/items/{item_id}/patch",
        data={"quantity": "3", "unit_price": "200", "note": ""},
    )
    assert other.status_code == 200
    assert "order-total-card" not in other.text

    mine = await tenant_client.post(
        f"/app/orders/{order_id}/items/{item_id}/patch",
        data={
            "quantity": "3",
            "unit_price": "200",
            "note": "pozn.",
            "page_expected_total": stale_page_total,
        },
    )
    assert mine.status_code == 200
    assert "order-total-card" not in mine.text
    assert "data-stale-total" in mine.text

    confirm = await tenant_client.post(
        f"/app/orders/{order_id}/transitions/confirmed",
        data={"expected_total": stale_page_total},
        follow_redirects=False,
    )
    assert "error=" in confirm.headers["location"]
    assert (await _order(owner_engine, order_id)).status.value == "quoted"


# ------------------------------------------------------------------ W2-3


def test_upload_allow_list() -> None:
    from app.services.attachment_service import is_allowed_upload

    # Unchanged: what passed before still passes.
    assert is_allowed_upload("application/pdf", "nabidka.pdf")
    assert is_allowed_upload("image/png", "foto.png")
    assert is_allowed_upload("application/octet-stream", "vykres.dwg")
    assert is_allowed_upload("application/octet-stream", "kusovnik.zip")
    # ZIP explicitly allowed (operator decision 2026-12-12), whatever the
    # browser calls it; a disguised executable is still refused.
    assert is_allowed_upload("application/zip", "vykresy.zip")
    assert is_allowed_upload("application/x-zip-compressed", "vykresy.zip")
    assert is_allowed_upload("", "VYKRESY.ZIP")
    assert not is_allowed_upload("application/zip", "vykresy.zip.exe")
    # New: CAD by extension whatever the MIME.
    assert is_allowed_upload("application/vnd.ms-pki.stl", "dil.stl")
    assert is_allowed_upload("", "sestava.STEP")
    assert is_allowed_upload("model/iges", "dil.igs")
    # Macro-free Office files (bills of materials).
    assert is_allowed_upload(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "kusovnik.xlsx"
    )
    # Blocked even as octet-stream.
    for name in ("setup.exe", "run.BAT", "page.html", "logo.svg", "makro.xlsm"):
        assert not is_allowed_upload("application/octet-stream", name), name
    # Still blocked by MIME.
    assert not is_allowed_upload("text/html", "x.txt")
    # Judged on the name as stored (Fable A-4): truncation and trailing dots.
    assert not is_allowed_upload("application/pdf", "A" * 251 + ".exe.pdf")
    assert not is_allowed_upload("application/octet-stream", "evil.exe.")
    assert not is_allowed_upload("application/octet-stream", "evil.exe ")


def test_cad_by_extension_is_stored_as_opaque() -> None:
    from app.services.attachment_service import stored_content_type, stored_filename

    assert stored_content_type("text/html", "a.dxf") == "application/octet-stream"
    assert stored_content_type("text/html", "a.pdf") == "application/pdf"
    assert stored_filename("C:\\Users\\x\\vykres.dxf") == "vykres.dxf"
    assert stored_filename("evil.exe. ") == "evil.exe"


# ------------------------------------------------------------------ W1-5


async def test_html_form_errors_are_pages_not_json(
    tenant_client, owner_engine, demo_tenant
) -> None:
    from urllib.parse import unquote
    from uuid import uuid4

    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id = await _new_order(tenant_client, seed["acme"].id)
    html = {"accept": "text/html,application/xhtml+xml"}

    # 422 (missing form field) on an order sub-path → back to the order.
    resp = await tenant_client.post(
        f"/app/orders/{order_id}/comments", data={}, headers=html, follow_redirects=False
    )
    assert resp.status_code == 303
    assert unquote(resp.headers["location"]).startswith(f"/app/orders/{order_id}?error=")

    # Same request without an HTML Accept keeps the JSON contract.
    api = await tenant_client.post(f"/app/orders/{order_id}/comments", data={})
    assert api.status_code == 422
    assert api.headers["content-type"].startswith("application/json")

    # A GET elsewhere renders the error page with the original status.
    page = await tenant_client.get("/set-lang", headers=html)
    assert page.status_code == 422
    assert page.headers["content-type"].startswith("text/html")
    _ = uuid4

    # An HTTPException 409 on an order sub-path (removing a line from a
    # confirmed order) also returns to the order instead of raw JSON.
    await tenant_client.post(
        f"/app/orders/{order_id}/items",
        data={"description": "X", "quantity": "1", "unit_price": "10"},
    )
    for step in ("submitted", "quoted", "confirmed"):
        await tenant_client.post(
            f"/app/orders/{order_id}/transitions/{step}", follow_redirects=False
        )
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker as _sm

    from app.models.order import OrderItem

    assert (await _order(owner_engine, order_id)).status.value == "confirmed"
    async with _sm(owner_engine)() as session:
        item_id = (
            (await session.execute(select(OrderItem.id).where(OrderItem.order_id == order_id)))
            .scalars()
            .first()
        )
    late = await tenant_client.post(
        f"/app/orders/{order_id}/items/{item_id}/delete", headers=html, follow_redirects=False
    )
    assert late.status_code == 303
    assert unquote(late.headers["location"]).startswith(f"/app/orders/{order_id}?error=")
    api_late = await tenant_client.post(f"/app/orders/{order_id}/items/{item_id}/delete")
    assert api_late.status_code == 409


# ----------------------------------------------------------------- W2-12


async def test_list_shows_the_requested_date_when_nothing_is_promised(
    tenant_client, owner_engine, demo_tenant
) -> None:
    from datetime import date, timedelta

    from tests.test_audit_2026_10_03_workflow import _set

    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id = await _new_order(tenant_client, seed["acme"].id)
    wanted = date.today() + timedelta(days=9)
    await _set(owner_engine, order_id, requested_delivery_at=wanted)

    html = (await tenant_client.get("/app/orders")).text
    assert "data-requested-due" in html
    assert wanted.strftime("%d.%m.%Y") in html


async def test_due_sort_places_requested_dates_among_promised_ones(
    tenant_client, owner_engine, demo_tenant
) -> None:
    """The Due column shows the requested date until one is promised, so the
    due sort must order by the same date — otherwise a requested 28.12. lands
    below a promised 06.01. and the sort looks broken (panel round 2)."""
    from datetime import date, timedelta

    from tests.test_audit_2026_10_03_workflow import _set

    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    early = await _new_order(tenant_client, seed["acme"].id, title="Pozadovano-brzy")
    late = await _new_order(tenant_client, seed["acme"].id, title="Slibeno-pozdeji")
    await _set(owner_engine, early, requested_delivery_at=date.today() + timedelta(days=3))
    await _set(owner_engine, late, promised_delivery_at=date.today() + timedelta(days=20))

    html = (await tenant_client.get("/app/orders?sort=due")).text
    assert html.index("Pozadovano-brzy") < html.index("Slibeno-pozdeji")
    html_desc = (await tenant_client.get("/app/orders?sort=-due")).text
    assert html_desc.index("Slibeno-pozdeji") < html_desc.index("Pozadovano-brzy")

    # Once promised, the promise decides, not the older wish.
    await _set(owner_engine, early, promised_delivery_at=date.today() + timedelta(days=40))
    html = (await tenant_client.get("/app/orders?sort=due")).text
    assert html.index("Slibeno-pozdeji") < html.index("Pozadovano-brzy")


async def test_csv_carries_the_requested_date(tenant_client, owner_engine, demo_tenant) -> None:
    """F-BE-012: the planner saw a date on screen and an empty cell in the file."""
    from datetime import date

    from tests.test_audit_2026_10_03_workflow import _set

    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id = await _new_order(tenant_client, seed["acme"].id)
    await _set(owner_engine, order_id, requested_delivery_at=date(2027, 3, 9))
    line = (await tenant_client.get("/app/orders.csv")).text.strip().splitlines()[1]
    assert line.split(";")[-1] == "09.03.2027"


async def test_archived_client_banner_stays_on_screen(
    tenant_client, owner_engine, demo_tenant
) -> None:
    """F-BE-011: app.js removes a role="status" without data-persistent."""
    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    await _archive(owner_engine, seed["acme"].id)
    html = (await tenant_client.get(f"/app/customers/{seed['acme'].id}")).text
    assert '<div role="status" data-persistent' in html


async def test_list_names_the_archived_customer(tenant_client, owner_engine, demo_tenant) -> None:
    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    await _new_order(tenant_client, seed["acme"].id, title="Archivní")
    await _archive(owner_engine, seed["acme"].id)
    html = (await tenant_client.get("/app/orders")).text
    assert "Archivní" in html
    assert "ACME" in html


async def test_archived_marker_is_not_the_audit_verb(
    tenant_client, owner_engine, demo_tenant
) -> None:
    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id = await _new_order(tenant_client, seed["acme"].id)
    await _archive(owner_engine, seed["acme"].id)
    html = (await tenant_client.get(f"/app/orders/{order_id}/edit")).text
    assert "archivoval" not in html  # the audit verb "archived client"
    assert re.search(r"ACME[^<]*\(archivov", html)


async def test_exports_page_keeps_the_queue(tenant_client, owner_engine, demo_tenant) -> None:
    await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    html = (await tenant_client.get("/app/admin/exports?queue=awaiting_quote")).text
    assert '<input type="hidden" name="queue" value="awaiting_quote">' in html
    bogus = (await tenant_client.get("/app/admin/exports?queue=evil")).text
    assert 'name="queue"' not in bogus


# ------------------------------------------------- panel round 3 (Fable G-1/2/6/9)


async def test_order_filter_form_is_not_hidden_behind_js_on_desktop(
    tenant_client, owner_engine, demo_tenant
) -> None:
    """The phone toggle is a sibling <details>; the form itself is shown by CSS
    from 640 px up, so desktop does not depend on app.js to see the filters."""
    import re

    await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")

    html = (await tenant_client.get("/app/orders")).text
    details = re.search(r"<details[^>]*data-order-filters[^>]*>", html).group(0)
    assert " open" not in details
    form = re.search(r"<form[^>]*data-order-filter-form[^>]*>", html).group(0)
    assert "sm:grid" in form and "peer-open:grid" in form
    # The form is outside the <details>, not nested in it.
    assert html.index("</details>", html.index("data-order-filters")) < html.index(
        "data-order-filter-form"
    )

    filtered = (await tenant_client.get("/app/orders?status=draft")).text
    assert " open" in re.search(r"<details[^>]*data-order-filters[^>]*>", filtered).group(0)

    # A dashboard work queue has its own banner: it neither counts nor unfolds.
    queued = (await tenant_client.get("/app/orders?queue=awaiting_quote")).text
    assert " open" not in re.search(r"<details[^>]*data-order-filters[^>]*>", queued).group(0)
    assert 'name="queue" value="awaiting_quote"' in queued


async def test_card_sort_link_keeps_filters_and_flips_direction(
    tenant_client, owner_engine, demo_tenant
) -> None:
    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    await _new_order(tenant_client, seed["acme"].id)
    html = (await tenant_client.get("/app/orders?status=draft&sort=due")).text
    hrefs = html.replace("&amp;", "&")
    assert "?status=draft&sort=-due" in hrefs
    assert 'aria-sort="ascending"' in html


async def test_admin_nav_is_not_active_on_sla_or_own_profile(
    tenant_client, owner_engine, demo_tenant
) -> None:
    await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    for path in ("/app/admin/sla", "/app/admin/profile"):
        html = (await tenant_client.get(path)).text
        summary = html[html.index("data-nav-dropdown") :]
        summary = summary[: summary.index("</summary>")]
        assert "bg-brand-100" not in summary, path
    users = (await tenant_client.get("/app/admin/users")).text
    summary = users[users.index("data-nav-dropdown") :]
    assert "bg-brand-100" in summary[: summary.index("</summary>")]


# ------------------------------------------- uploads past draft (2026-12-12)

_UPLOAD_FORM = 'action="/app/orders/{id}/attachments"'


async def test_staff_can_attach_a_file_to_an_order_in_production(
    tenant_client, owner_engine, demo_tenant
) -> None:
    from app.models.enums import OrderStatus
    from tests.test_audit_2026_10_03_workflow import _set

    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id = await _new_order(tenant_client, seed["acme"].id)
    form = _UPLOAD_FORM.format(id=order_id)

    await _set(owner_engine, order_id, status=OrderStatus.IN_PRODUCTION)
    html = (await tenant_client.get(f"/app/orders/{order_id}")).text
    assert form in html
    assert "DOCX, CSV, TXT, ZIP" in html

    # Cancelled orders take no new files.
    await _set(owner_engine, order_id, status=OrderStatus.CANCELLED)
    assert form not in (await tenant_client.get(f"/app/orders/{order_id}")).text


async def test_contact_upload_form_still_only_on_drafts(
    tenant_client, owner_engine, demo_tenant
) -> None:
    from app.models.enums import OrderStatus
    from tests.test_audit_2026_10_03_workflow import _set

    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "jan@acme.cz", "contactpass")
    order_id = await _new_order(tenant_client, seed["acme"].id)
    form = _UPLOAD_FORM.format(id=order_id)
    assert form in (await tenant_client.get(f"/app/orders/{order_id}")).text

    await _set(owner_engine, order_id, status=OrderStatus.IN_PRODUCTION)
    assert form not in (await tenant_client.get(f"/app/orders/{order_id}")).text
