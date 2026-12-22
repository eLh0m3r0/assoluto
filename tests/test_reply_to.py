"""Answers to portal e-mail reach the right person (F-BIZ-013)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest
from sqlalchemy import text

from app.email import outbox
from app.email.sender import CaptureSender, SmtpSender, render_email
from app.models.enums import OrderStatus
from app.services import notification_service as ns
from app.tasks import email_tasks
from tests.test_notification_privacy import _load_order
from tests.test_notification_routing import BASE_URL, _seed

STAFF = "staff0@4mex.cz"
CONTACT = "jan@acme.cz"


# ------------------------------------------------------------- header


class _FakeSmtp:
    sent: ClassVar[list] = []

    def __init__(self, *args, **kwargs) -> None: ...
    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None: ...
    def __getattr__(self, name):
        return lambda *a, **k: None

    def send_message(self, msg, *args, **kwargs) -> None:
        _FakeSmtp.sent.append(msg)


@pytest.mark.parametrize(
    ("reply_to", "header"),
    [
        ("jan@acme.cz", "jan@acme.cz"),
        (None, None),
        ("jan@acme.cz\r\nBcc: victim@x.cz", None),
        ("jan@acme.cz, victim@x.cz", None),
    ],
)
def test_smtp_header_is_one_safe_address_or_absent(settings, monkeypatch, reply_to, header) -> None:
    import smtplib

    _FakeSmtp.sent = []
    monkeypatch.setattr(smtplib, "SMTP", _FakeSmtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", _FakeSmtp)
    SmtpSender(settings).send(to="a@b.cz", subject="s", html="h", text="t", reply_to=reply_to)
    [msg] = _FakeSmtp.sent  # the mail itself always goes out
    assert msg["Reply-To"] == header
    assert msg["Bcc"] is None


def test_line_breaks_in_a_title_do_not_break_the_subject() -> None:
    mail = render_email(
        "contact_message", {"name": "Jan\r\nBcc: x@y.cz", "email": "a@b.cz", "message": "m"}
    )
    assert "\n" not in mail.subject and "\r" not in mail.subject


# ------------------------------------------------------- order notifications


async def _payloads(owner_engine, tenant, settings, builder, *, contacts=None, **kwargs):
    seeded = await _seed(owner_engine, tenant.id, contacts=contacts or [{"email": CONTACT}])
    session, order = await _load_order(owner_engine, seeded["order"].id)
    try:
        return await builder(
            session, tenant=tenant, order=order, base_url=BASE_URL, settings=settings, **kwargs
        )
    finally:
        await session.close()


def _comment(author: str, *, staff: bool) -> dict:
    return {
        "author_email": author,
        "author_name": "A",
        "author_is_staff": staff,
        "body": "Hello",
    }


@pytest.mark.postgres
async def test_staff_can_answer_the_customer_directly(owner_engine, demo_tenant, settings) -> None:
    [payload] = await _payloads(
        owner_engine,
        demo_tenant,
        settings,
        ns.build_order_comment,
        **_comment(CONTACT, staff=False),
    )
    assert payload.recipient.email == STAFF
    assert payload.reply_to == CONTACT


@pytest.mark.postgres
async def test_customer_replies_to_the_configured_address(
    owner_engine, demo_tenant, settings
) -> None:
    demo_tenant.settings["reply_to_email"] = "zakazky@4mex.cz"
    payloads = await _payloads(
        owner_engine, demo_tenant, settings, ns.build_order_comment, **_comment(STAFF, staff=True)
    )
    assert [p.reply_to for p in payloads] == ["zakazky@4mex.cz"]
    assert "no_reply_hint" not in payloads[0].context()


@pytest.mark.postgres
@pytest.mark.parametrize("billing", [STAFF, STAFF.upper(), "", "not an address"])
async def test_staff_login_is_never_shown_to_a_customer(
    owner_engine, demo_tenant, settings, billing
) -> None:
    """The billing address of a small shop is usually the owner's login."""
    demo_tenant = replace(demo_tenant, billing_email=billing)
    payloads = await _payloads(
        owner_engine, demo_tenant, settings, ns.build_order_comment, **_comment(STAFF, staff=True)
    )
    [payload] = payloads
    assert payload.reply_to is None
    mail = render_email(payload.template, payload.context(), locale="en")
    for part in (mail.html, mail.text):
        assert STAFF not in part.lower()
        assert "do not reply to this email" in part


@pytest.mark.postgres
async def test_status_change_and_digest_carry_the_address(
    owner_engine, demo_tenant, settings
) -> None:
    demo_tenant.settings["reply_to_email"] = "zakazky@4mex.cz"
    payloads = await _payloads(
        owner_engine,
        demo_tenant,
        settings,
        ns.build_order_status_changed,
        actor_email=STAFF,
        actor_is_contact=False,
        to_status=OrderStatus.READY,
    )
    assert [p.reply_to for p in payloads] == ["zakazky@4mex.cz"]
    [digest] = ns.merge_for_digest([*payloads, *payloads])
    assert digest.reply_to == "zakazky@4mex.cz"


@pytest.mark.postgres
async def test_every_customer_template_shows_the_hint(owner_engine, demo_tenant, settings) -> None:
    for template in (
        "order_created",
        "order_comment",
        "order_attachment",
        "order_status_changed",
        "order_digest",
        "quote_reminder",
        "weekly_summary",
    ):
        source = email_tasks.render_email(
            template,
            {"no_reply_hint": True, "orders": [], "status_label": "Ready", "order_count": 2},
            locale="en",
        )
        for part in (source.html, source.text):
            assert "do not reply to this email" in part, template


# --------------------------------------------------------------- outbox


@pytest.mark.postgres
async def test_reply_to_survives_a_retry(owner_engine, wipe_db, monkeypatch) -> None:
    from tests.test_email_reliability import ExplodingSender

    monkeypatch.setattr(email_tasks, "_BACKOFF_BASE_SECONDS", 0)
    email_tasks.send_contact_message(
        ExplodingSender(), to="op@assoluto.example", name="Jan", email=CONTACT, message="Hi"
    )
    async with owner_engine.connect() as conn:
        stored = (await conn.execute(text("SELECT reply_to FROM email_outbox"))).scalars().all()
    assert stored == [CONTACT]  # the lead is not lost with the SMTP outage

    capture = CaptureSender()
    await outbox.drain_outbox_now(capture, now=datetime.now(UTC) + timedelta(hours=1))
    assert [m.reply_to for m in capture.outbox] == [CONTACT]


# ------------------------------------------------------------- settings page


@pytest.mark.postgres
async def test_supplier_sets_and_clears_the_address(
    tenant_client, owner_engine, demo_tenant
) -> None:
    from tests.test_customers_growth import _login
    from tests.test_customers_growth import _seed as seed_shop

    shop = await seed_shop(owner_engine, demo_tenant.id)
    capture = CaptureSender()
    tenant_client._transport.app.state.email_sender = capture
    await _login(tenant_client, "owner@4mex.cz")
    url = "/app/admin/tenant-settings"

    async def save(value: str):
        return await tenant_client.post(
            url,
            data={
                "default_locale": "cs",
                "timezone": "Europe/Prague",
                "price_note": "",
                "reply_to_email": value,
            },
        )

    async def stored():
        async with owner_engine.connect() as conn:
            return (
                await conn.execute(
                    text("SELECT settings->>'reply_to_email' FROM tenants WHERE id = :id"),
                    {"id": demo_tenant.id},
                )
            ).scalar_one()

    assert (await save("Zakazky@4mex.cz")).status_code == 303
    assert await stored() == "zakazky@4mex.cz"
    assert 'value="zakazky@4mex.cz"' in (await tenant_client.get(url)).text

    bad = await save("a@x.cz, b@y.cz")
    assert bad.status_code == 400
    assert await stored() == "zakazky@4mex.cz"

    await tenant_client.post(
        f"/app/customers/{shop['customer'].id}/contacts",
        data={"email": "new@x.cz", "full_name": "New"},
    )
    assert [m.reply_to for m in capture.outbox] == ["zakazky@4mex.cz"]

    assert (await save("")).status_code == 303
    assert await stored() is None
