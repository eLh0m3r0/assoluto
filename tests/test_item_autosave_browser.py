"""The order-page scripts in a real browser: htmx queue, focus, typing.

These bugs (audit 2026-12-22, F-BE-001 / F-BE-002 / F-UX-003 / F-UX-005)
were invisible to HTTP-level tests: the server was right, the page threw
the keystrokes away. Uses the installed Chrome with its sandbox on; the
module is skipped where there is none.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
from decimal import Decimal

import pytest
import uvicorn
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.main import create_app
from app.models.enums import OrderStatus
from app.models.order import Order, OrderComment, OrderItem
from tests.test_orders_item_autosave import _create_draft_with_item, _login, _seed

playwright_api = pytest.importorskip("playwright.async_api")
pytestmark = pytest.mark.postgres


class _Uvicorn(uvicorn.Server):
    """Leaves Ctrl+C to pytest."""

    def capture_signals(self):
        return contextlib.nullcontext()


class _Server:
    """The app on a real port, with an optional delay on item saves.

    Runs in the test's own event loop: the app's database engine is
    shared with the ASGI client and must not be used from two loops.
    """

    def __init__(self, settings) -> None:
        self.delay = 0.0
        self.patches = 0
        app = create_app(settings)

        async def slow(scope, receive, send):
            if scope["type"] == "http" and scope["path"].endswith("/patch"):
                self.patches += 1
                await asyncio.sleep(self.delay)
            await app(scope, receive, send)

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.server = _Uvicorn(
            uvicorn.Config(
                slow,
                host="127.0.0.1",
                port=self.port,
                log_level="error",
                lifespan="off",
                ws="none",
                timeout_graceful_shutdown=2,
            )
        )

    async def __aenter__(self) -> _Server:
        self.task = asyncio.create_task(self.server.serve())
        async with asyncio.timeout(10):
            while not self.server.started:
                await asyncio.sleep(0.02)
        return self

    async def __aexit__(self, *exc) -> None:
        self.server.should_exit = True
        await self.task


@pytest.fixture
async def order_page(settings, tenant_client, owner_engine, demo_tenant):
    """(page, server, order id, item ids) for a draft with two lines."""
    seed = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "staff@4mex.cz", "staffpass")
    order_id, _ = await _create_draft_with_item(
        tenant_client, owner_engine, customer_id=seed["acme"].id
    )
    await tenant_client.post(
        f"/app/orders/{order_id}/items",
        data={"description": "Hřídel", "quantity": "1", "unit_price": "200"},
    )
    sm = async_sessionmaker(owner_engine)
    async with sm() as session:
        stmt = select(OrderItem.id).where(OrderItem.order_id == order_id)
        item_ids = (await session.execute(stmt.order_by(OrderItem.position))).scalars().all()

    async with playwright_api.async_playwright() as p:
        try:
            browser = await p.chromium.launch(channel="chrome", chromium_sandbox=True)
        except playwright_api.Error as exc:
            if "is not found" in str(exc):
                pytest.skip("Google Chrome is not installed")
            raise
        async with _Server(settings) as server:
            context = await browser.new_context(
                base_url=f"http://127.0.0.1:{server.port}",
                extra_http_headers={"X-Tenant-Slug": demo_tenant.slug},
            )
            page = await context.new_page()
            page.set_default_timeout(5000)
            await page.goto("/auth/login")
            await page.fill("input[name=email]", "staff@4mex.cz")
            await page.fill("input[name=password]", "staffpass")
            await page.press("input[name=password]", "Enter")
            await page.wait_for_url("**/app")
            await page.goto(f"/app/orders/{order_id}")
            yield page, server, order_id, item_ids
            await browser.close()


async def _stored(owner_engine, item_id) -> OrderItem:
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session:
        return (
            await session.execute(select(OrderItem).where(OrderItem.id == item_id))
        ).scalar_one()


async def _order(owner_engine, order_id) -> Order:
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session:
        return await session.get(Order, order_id)


def _transition_button(page, order_id):
    form = page.locator(f'form[action="/app/orders/{order_id}/transitions/submitted"]')
    return form.last.locator("button")


async def _settled(page) -> None:
    """Wait until every queued save has been answered."""
    await page.evaluate("document.activeElement && document.activeElement.blur()")
    await page.wait_for_timeout(200)
    await page.wait_for_load_state("networkidle")
    await page.wait_for_timeout(100)


def _field(item_id, name: str) -> str:
    return f'[id="item-{item_id}-{name}"]'


@pytest.mark.parametrize(("latency", "key_delay"), [(0.08, 120), (0.6, 90)])
async def test_price_typed_right_after_quantity_is_stored_whole(
    order_page, owner_engine, latency, key_delay
) -> None:
    page, server, _, (first, _second) = order_page
    server.delay = latency
    await page.fill(_field(first, "quantity"), "2")
    await page.press(_field(first, "quantity"), "Tab")
    price = page.locator(_field(first, "unit_price"))
    await price.press("ControlOrMeta+a")
    await price.press_sequentially("1234.50", delay=key_delay)
    assert await price.input_value() == "1234.50"
    await _settled(page)
    item = await _stored(owner_engine, first)
    assert (item.quantity, item.unit_price) == (Decimal("2"), Decimal("1234.50"))
    # The header total and what the confirm form will post follow.
    card = page.locator("#order-total-card")
    assert await card.get_attribute("data-expected-total") == "2669.00"


async def test_slow_connection_loses_no_edit(order_page, owner_engine) -> None:
    """F-BE-002: a second edit of row 1 used to strand row 2's save."""
    page, server, _, (first, second) = order_page
    server.delay = 0.8
    await page.fill(_field(first, "unit_price"), "110")
    await page.fill(_field(first, "quantity"), "4")
    await page.fill(_field(second, "unit_price"), "220")
    await _settled(page)
    assert server.patches == 3
    a, b = await _stored(owner_engine, first), await _stored(owner_engine, second)
    assert (a.unit_price, a.quantity, b.unit_price) == (110, 4, 220)
    assert await page.locator("[data-row-error]").count() == 0


async def test_same_field_twice_is_not_a_conflict_with_itself(order_page, owner_engine) -> None:
    page, server, _, (first, _second) = order_page
    server.delay = 0.5
    for value in ("110", "120"):
        await page.fill(_field(first, "unit_price"), value)
        await page.press(_field(first, "unit_price"), "Enter")
    await _settled(page)
    assert (await _stored(owner_engine, first)).unit_price == 120
    assert await page.locator("[data-row-error]").count() == 0


async def test_colleagues_price_survives_and_the_page_says_so(
    order_page, tenant_client, owner_engine
) -> None:
    page, _, order_id, (first, _second) = order_page
    url = f"/app/orders/{order_id}/items/{first}/patch"
    await tenant_client.post(url, data={"unit_price": "250"})

    await page.fill(_field(first, "note"), "nerez")
    await _settled(page)
    item = await _stored(owner_engine, first)
    assert (item.unit_price, item.notes) == (250, "nerez")

    await page.fill(_field(first, "unit_price"), "90")
    await _settled(page)
    assert (await _stored(owner_engine, first)).unit_price == 250
    assert "250.00" in await page.locator("[data-row-error]").inner_text()
    # The field shows the truth; typing the value again is a decision.
    assert await page.input_value(_field(first, "unit_price")) == "250.00"
    await page.fill(_field(first, "unit_price"), "90")
    await _settled(page)
    assert (await _stored(owner_engine, first)).unit_price == 90


async def test_status_button_waits_for_the_save(order_page, owner_engine) -> None:
    page, server, order_id, (first, _second) = order_page
    server.delay = 0.7
    await page.fill(_field(first, "unit_price"), "333")
    form = page.locator(f'form[action="/app/orders/{order_id}/transitions/submitted"]')
    async with page.expect_navigation():
        await form.last.locator("button").click()
    assert (await _stored(owner_engine, first)).unit_price == 333
    sm = async_sessionmaker(owner_engine)
    async with sm() as session:
        order = await session.get(Order, order_id)
    assert (order.status, order.quoted_total) == (OrderStatus.SUBMITTED, 1199)


async def test_failed_save_is_marked_and_keeps_the_value(order_page) -> None:
    page, _, _, (first, _second) = order_page
    await page.route("**/patch", lambda route: route.abort())
    await page.fill(_field(first, "unit_price"), "77")
    await _settled(page)
    assert await page.input_value(_field(first, "unit_price")) == "77"
    assert await page.locator(f'[id="item-row-{first}"] [data-row-error]').count() == 1
    await page.unroute("**/patch")
    await page.fill(_field(first, "unit_price"), "78")
    await _settled(page)
    assert await page.locator("[data-row-error]").count() == 0


async def test_other_fields_save_does_not_hide_an_unsaved_price(order_page, owner_engine) -> None:
    """Review of the redesign: a green "Saved" covered the failed price."""
    page, _, order_id, (first, _second) = order_page
    await page.route("**/patch", lambda route: route.abort())
    await page.fill(_field(first, "unit_price"), "77")
    await _settled(page)
    await page.unroute("**/patch")
    await page.fill(_field(first, "quantity"), "5")
    await _settled(page)
    row = page.locator(f'[id="item-row-{first}"]')
    assert await row.locator("[data-row-error]").count() == 1
    assert await row.locator("[data-row-saved]").count() == 0
    # The status button stores it first, then goes on.
    async with page.expect_navigation():
        await _transition_button(page, order_id).click()
    assert (await _stored(owner_engine, first)).unit_price == 77
    assert (await _order(owner_engine, order_id)).status == OrderStatus.SUBMITTED


async def test_status_button_refuses_while_a_value_is_invalid(order_page, owner_engine) -> None:
    page, _, order_id, (first, second) = order_page
    # Clicked straight from the field, without leaving it first.
    await page.fill(_field(first, "quantity"), "0")
    await _transition_button(page, order_id).click()
    await _settled(page)
    assert (await _order(owner_engine, order_id)).status == OrderStatus.DRAFT
    assert await page.locator(f'[id="item-row-{first}"] [data-row-error]').count() == 1
    # An unreadable number ("12-3") reports an empty value.
    await page.fill(_field(first, "quantity"), "1")
    price = page.locator(_field(second, "unit_price"))
    await price.press("ControlOrMeta+a")
    await price.press_sequentially("12-3")
    await _transition_button(page, order_id).click()
    await _settled(page)
    assert (await _order(owner_engine, order_id)).status == OrderStatus.DRAFT
    assert (await _stored(owner_engine, second)).unit_price == 200
    await price.fill("150")
    async with page.expect_navigation():
        await _transition_button(page, order_id).click()
    assert (await _order(owner_engine, order_id)).status == OrderStatus.SUBMITTED


async def test_conflict_stops_the_status_button_once(
    order_page, tenant_client, owner_engine
) -> None:
    page, _, order_id, (first, _second) = order_page
    await tenant_client.post(
        f"/app/orders/{order_id}/items/{first}/patch", data={"unit_price": "250"}
    )
    await page.fill(_field(first, "unit_price"), "90")
    await _transition_button(page, order_id).click()
    await _settled(page)
    assert (await _order(owner_engine, order_id)).status == OrderStatus.DRAFT
    async with page.expect_navigation():
        await _transition_button(page, order_id).click()
    assert (await _order(owner_engine, order_id)).status == OrderStatus.SUBMITTED


async def test_double_click_while_saving_sends_one_comment(order_page, owner_engine) -> None:
    page, server, order_id, (first, _second) = order_page
    server.delay = 0.8
    await page.fill("textarea[name=body]", "Jen jednou")
    await page.fill(_field(first, "unit_price"), "61")
    button = page.locator(f'form[action="/app/orders/{order_id}/comments"] button[type=submit]')
    async with page.expect_navigation():
        await button.click()
        await button.click()
    sm = async_sessionmaker(owner_engine)
    async with sm() as session:
        assert await session.scalar(select(func.count()).select_from(OrderComment)) == 1


async def test_quick_search_opens_what_was_typed(
    order_page, tenant_client, owner_engine, demo_tenant
) -> None:
    """F-UX-005: Enter opened the result of the previous query."""
    page, _, order_id, _ = order_page
    seed_customer = (await tenant_client.get(f"/app/orders/{order_id}/edit")).text.split(
        'name="customer_id"'
    )[1]
    customer_id = seed_customer.split('option value="')[1].split('"')[0]
    second = await tenant_client.post(
        "/app/orders",
        data={"title": "Druhá", "customer_id": customer_id},
        follow_redirects=False,
    )
    other_id = second.headers["location"].rsplit("/", 1)[-1].split("?")[0]
    await page.keyboard.press("ControlOrMeta+k")
    box = page.locator("#palette-input")
    await box.press_sequentially("Autosave", delay=20)
    await page.wait_for_selector("[data-palette-item]")
    await box.fill("")
    await box.press_sequentially("Druhá", delay=20)
    async with page.expect_navigation():
        await box.press("Enter")
    assert page.url.endswith(other_id)
