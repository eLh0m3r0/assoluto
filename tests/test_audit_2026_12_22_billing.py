"""Regression tests for the 2026-12-22 audit — billing and platform.

F-BIZ-001 / 002 / 008, F-SEC-003 / 006 / 008 / 010 / 011,
F-BE-007 and F-BE-011.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

import pytest
from httpx import ASGITransport
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.email.sender import CaptureSender
from app.main import create_app
from app.models.enums import UserRole
from app.models.tenant import Tenant
from app.models.user import User
from app.platform.billing.models import Plan, Subscription
from app.platform.models import Identity, TenantMembership
from app.platform.service import (
    AccountDisabled,
    InvalidCredentials,
    authenticate_identity,
    create_tenant_with_owner,
    on_user_password_changed,
)
from app.security import credential_hooks
from app.security.passwords import hash_password, verify_password
from app.services.auth_service import (
    change_user_password,
    reset_password_with_token,
)
from app.tasks import periodic
from app.tasks.periodic import (
    BILLING_NOTICES_SENT_KEY,
    CANCEL_GRACE_DAYS,
    CONTINUE_REQUEST_EXTENSION_DAYS,
    PAST_DUE_GRACE_DAYS,
    enforce_canceled_subscriptions,
    expire_demo_trials,
    send_billing_notices,
)
from tests.conftest import CsrfAwareClient

pytestmark = pytest.mark.postgres

NOW = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
EN = {"Accept-Language": "en"}
SECRET = "correct-horse-battery-staple"


def _sm(owner_engine):
    return async_sessionmaker(owner_engine, expire_on_commit=False)


async def _seed(
    owner_engine, *, status: str = "trialing", email: str | None = None, **sub_fields
) -> tuple[Tenant, User, Identity]:
    """Tenant + admin with a verified platform identity + Starter subscription."""
    slug = f"aud-{uuid4().hex[:8]}"
    email = email or f"owner@{slug}.example"
    async with _sm(owner_engine)() as s, s.begin():
        tenant = Tenant(
            id=uuid4(),
            slug=slug,
            name=f"Audit {slug}",
            billing_email=email,
            storage_prefix=f"tenants/{slug}/",
            is_active=True,
        )
        s.add(tenant)
        await s.flush()
        user = User(
            id=uuid4(),
            tenant_id=tenant.id,
            email=email,
            full_name="Owner",
            role=UserRole.TENANT_ADMIN,
            password_hash=hash_password(SECRET),
        )
        identity = (
            await s.execute(select(Identity).where(Identity.email == email))
        ).scalar_one_or_none()
        if identity is None:
            identity = Identity(
                id=uuid4(),
                email=email,
                full_name="Owner",
                password_hash=hash_password(SECRET),
                email_verified_at=NOW,
            )
        s.add_all([user, identity])
        await s.flush()
        s.add(
            TenantMembership(
                id=uuid4(), identity_id=identity.id, tenant_id=tenant.id, user_id=user.id
            )
        )
        plan = (await s.execute(select(Plan).where(Plan.code == "starter"))).scalar_one()
        s.add(Subscription(tenant_id=tenant.id, plan_id=plan.id, status=status))
    if sub_fields:
        await _set_sub(owner_engine, tenant.id, **sub_fields)
    return tenant, user, identity


async def _set_sub(owner_engine, tenant_id, **fields) -> None:
    assignments = ", ".join(f"{k} = :{k}" for k in fields)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(f"UPDATE platform_subscriptions SET {assignments} WHERE tenant_id = :t"),
            {**fields, "t": tenant_id},
        )


async def _sub(owner_engine, tenant_id) -> Subscription:
    async with _sm(owner_engine)() as s:
        return (
            await s.execute(select(Subscription).where(Subscription.tenant_id == tenant_id))
        ).scalar_one()


async def _tenant(owner_engine, tenant_id) -> Tenant:
    async with _sm(owner_engine)() as s:
        return (await s.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one()


async def _identity(owner_engine, identity_id) -> Identity:
    async with _sm(owner_engine)() as s:
        return (await s.execute(select(Identity).where(Identity.id == identity_id))).scalar_one()


@pytest.fixture
async def platform(settings, wipe_db, owner_engine) -> AsyncIterator[CsrfAwareClient]:
    """Production shape: platform on, Stripe off, no demo checkout."""
    from app.platform.deps import reset_platform_engine

    settings.feature_platform = True
    settings.stripe_secret_key = ""
    settings.early_access_until = None
    settings.platform_operator_email = "operator@assoluto.example"
    async with owner_engine.begin() as conn:
        for table in (
            "platform_tenant_memberships",
            "platform_identities",
            "platform_subscriptions",
        ):
            await conn.execute(text(f"DELETE FROM {table}"))
    reset_platform_engine()
    app = create_app(settings)
    app.state.email_sender = CaptureSender()
    async with CsrfAwareClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as ac:
        ac.sender = app.state.email_sender
        yield ac
    reset_platform_engine()
    credential_hooks.set_user_password_listener(None)


@pytest.fixture
def offline_checkout(monkeypatch, settings):
    monkeypatch.setattr(
        type(settings), "billing_demo_checkout_allowed", property(lambda self: False)
    )


async def _login(client, email: str, password: str = SECRET) -> None:
    resp = await client.post(
        "/platform/login", data={"email": email, "password": password}, follow_redirects=False
    )
    assert resp.status_code == 303, resp.text[:300]


async def _login_root(client, owner_engine) -> None:
    async with _sm(owner_engine)() as s, s.begin():
        s.add(
            Identity(
                id=uuid4(),
                email="root@platform.example",
                full_name="Root",
                password_hash=hash_password("rootpass"),
                is_platform_admin=True,
                email_verified_at=NOW,
            )
        )
    await _login(client, "root@platform.example", "rootpass")


async def _run_daily(owner_engine, tenant_id, start: datetime, days: int) -> list[tuple[int, str]]:
    """The real daily order: expire → enforce → notices. Returns
    ``(day, subject)`` per mail and ``(day, "OFF")`` for the cut."""
    log: list[tuple[int, str]] = []
    for day in range(days):
        now = start + timedelta(days=day)
        await expire_demo_trials(now=now)
        await enforce_canceled_subscriptions(now=now)
        capture = CaptureSender()
        await send_billing_notices(now=now, sender=capture)
        await send_billing_notices(now=now, sender=capture)  # idempotent
        log += [(day, m.subject) for m in capture.outbox]
        if not (await _tenant(owner_engine, tenant_id)).is_active:
            log.append((day, "OFF"))
            break
    return log


# ============================================================== F-BIZ-002


async def test_unpaid_invoice_gets_notices_and_21_days(settings, platform, owner_engine) -> None:
    settings.default_locale = "en"
    paid_until = NOW + timedelta(days=12, hours=-1)
    tenant, _, _ = await _seed(
        owner_engine,
        status="active",
        current_period_end=paid_until,
        status_changed_at=NOW - timedelta(days=30),
    )
    log = await _run_daily(owner_engine, tenant.id, NOW, 60)
    kinds = [
        "op" if s.startswith("Paid until") else "overdue" if s.startswith("Payment overdue") else s
        for _, s in log
    ]
    assert [k if not k.startswith("Your portal") else "final" for k in kinds] == [
        "op",
        "op",
        "overdue",
        "final",
        "OFF",
    ]
    days = [d for d, _ in log]
    assert days[:3] == [2, 9, 12]  # 10 and 3 days before, then the day it is overdue
    # Terms: more than 14 days overdue, at least 7 days after the last notice.
    assert days[4] - days[2] > 14 + 6
    assert days[4] - days[3] >= 7
    sub = await _sub(owner_engine, tenant.id)
    assert sub.status == "past_due"
    assert sub.canceled_at is None


async def test_operator_alert_goes_to_the_operator(settings, platform, owner_engine) -> None:
    tenant, _, _ = await _seed(
        owner_engine,
        status="active",
        current_period_end=NOW + timedelta(days=3),
        status_changed_at=NOW - timedelta(days=30),
    )
    capture = CaptureSender()
    assert await send_billing_notices(now=NOW, sender=capture) == 1
    [mail] = capture.outbox
    assert mail.to == "operator@assoluto.example"
    assert f"/platform/admin/tenants/{tenant.id}/subscription" in mail.text


async def test_late_payment_saved_in_the_form_restores_active(platform, owner_engine) -> None:
    tenant, _, _ = await _seed(
        owner_engine, status="past_due", status_changed_at=NOW, current_period_end=NOW
    )
    await _login_root(platform, owner_engine)
    until = (NOW + timedelta(days=60)).date().isoformat()
    await platform.post(
        f"/platform/admin/tenants/{tenant.id}/subscription",
        data={"plan_code": "starter", "trial_ends_at": "", "current_period_end": until},
        follow_redirects=False,
    )
    assert (await _sub(owner_engine, tenant.id)).status == "active"


async def test_past_due_banner_says_nothing_about_stripe(
    settings, tenant_client, owner_engine, demo_tenant
) -> None:
    settings.feature_platform = True
    async with _sm(owner_engine)() as s, s.begin():
        s.add(
            User(
                id=uuid4(),
                tenant_id=demo_tenant.id,
                email="admin@4mex.cz",
                full_name="Admin",
                role=UserRole.TENANT_ADMIN,
                password_hash=hash_password(SECRET),
            )
        )
        plan = (await s.execute(select(Plan).where(Plan.code == "starter"))).scalar_one()
        s.add(Subscription(tenant_id=demo_tenant.id, plan_id=plan.id, status="past_due"))
    await tenant_client.post("/auth/login", data={"email": "admin@4mex.cz", "password": SECRET})
    html = (await tenant_client.get("/app", headers=EN)).text
    assert "We have not received your payment yet" in html
    assert "Stripe" not in html


# ============================================================== F-BIZ-001


async def test_trial_end_sends_a_notice_and_a_last_warning(
    settings, platform, owner_engine
) -> None:
    settings.default_locale = "en"
    end = NOW - timedelta(hours=9)
    tenant, _, _ = await _seed(owner_engine, trial_ends_at=end, current_period_end=end)
    log = await _run_daily(owner_engine, tenant.id, NOW, 10)
    assert [s.split(":")[0].split(" on ")[0] for _, s in log] == [
        "The free period has ended",
        "Your portal will be switched off",
        "OFF",
    ]
    assert log[1][0] < log[2][0]


async def test_open_request_moves_the_cut_by_14_days_once(settings, platform, owner_engine) -> None:
    settings.default_locale = "en"
    end = NOW - timedelta(hours=9)
    fields = {"trial_ends_at": end, "current_period_end": end}
    plain, _, _ = await _seed(owner_engine, **fields)
    asked, _, _ = await _seed(owner_engine, **fields, continue_requested_at=NOW - timedelta(days=2))
    off = {}
    for day in range(40):
        now = NOW + timedelta(days=day)
        await expire_demo_trials(now=now)
        await enforce_canceled_subscriptions(now=now)
        for tenant in (plain, asked):
            if not (await _tenant(owner_engine, tenant.id)).is_active:
                off.setdefault(tenant.id, day)
    assert off[plain.id] == CANCEL_GRACE_DAYS
    assert off[asked.id] == CANCEL_GRACE_DAYS + CONTINUE_REQUEST_EXTENSION_DAYS


async def test_cutoff_sql_and_python_agree_on_the_extension(platform, owner_engine) -> None:
    for status, grace in (("canceled", CANCEL_GRACE_DAYS), ("past_due", PAST_DUE_GRACE_DAYS)):
        for requested in (None, NOW):
            for stripe_id in (None, "sub_x"):
                tenant, _, _ = await _seed(
                    owner_engine,
                    status=status,
                    current_period_end=NOW,
                    status_changed_at=NOW,
                    continue_requested_at=requested,
                    stripe_subscription_id=stripe_id,
                )
                cutoff = periodic.access_cutoff(
                    status,
                    current_period_end=NOW,
                    status_changed_at=NOW,
                    continue_requested_at=requested,
                    stripe_managed=stripe_id is not None,
                )
                extended = requested is not None and stripe_id is None
                assert cutoff == NOW + timedelta(
                    days=grace + (CONTINUE_REQUEST_EXTENSION_DAYS if extended else 0)
                )
                await enforce_canceled_subscriptions(now=cutoff - timedelta(minutes=1))
                assert (await _tenant(owner_engine, tenant.id)).is_active
                await enforce_canceled_subscriptions(now=cutoff + timedelta(minutes=1))
                assert not (await _tenant(owner_engine, tenant.id)).is_active


async def test_self_cancel_gets_no_expiry_notice(settings, platform, owner_engine) -> None:
    """They cancelled themselves: only the last warning before the cut."""
    settings.default_locale = "en"
    tenant, _, _ = await _seed(
        owner_engine,
        status="canceled",
        current_period_end=NOW + timedelta(days=5),
        canceled_at=NOW,
    )
    log = await _run_daily(owner_engine, tenant.id, NOW, 20)
    assert [s.split(" on ")[0] for _, s in log] == ["Your portal will be switched off", "OFF"]


async def test_unverified_owner_gets_no_notice_and_no_marker(platform, owner_engine) -> None:
    end = NOW - timedelta(hours=2)
    tenant, _, identity = await _seed(owner_engine, trial_ends_at=end, current_period_end=end)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE platform_identities SET email_verified_at = NULL WHERE id = :i"),
            {"i": identity.id},
        )
    await expire_demo_trials(now=NOW)
    capture = CaptureSender()
    assert await send_billing_notices(now=NOW, sender=capture) == 0
    assert BILLING_NOTICES_SENT_KEY not in ((await _tenant(owner_engine, tenant.id)).settings or {})


async def test_asking_for_an_invoice_before_the_end(
    settings, platform, owner_engine, offline_checkout
) -> None:
    settings.early_access_until = (NOW + timedelta(days=40)).date()
    end = NOW + timedelta(days=5)
    tenant, _, identity = await _seed(owner_engine, trial_ends_at=end, current_period_end=end)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE tenants SET settings = CAST(:s AS jsonb) WHERE id = :t",
            ),
            {
                "t": tenant.id,
                "s": '{"billing_name": "A", "billing_ico": "12345678", "billing_address": "B"}',
            },
        )
    await _login(platform, identity.email)

    html = (await platform.get("/platform/billing", headers=EN)).text
    assert "Ask for an invoice" in html

    for _ in range(2):  # the second click neither extends nor mails again
        resp = await platform.post("/platform/billing/checkout/starter", follow_redirects=False)
        assert resp.status_code == 303
        assert "checkout=offline" in resp.headers["location"], resp.headers["location"]
    first = (await _sub(owner_engine, tenant.id)).continue_requested_at
    assert first is not None
    operator_mails = [m for m in platform.sender.outbox if m.to == "operator@assoluto.example"]
    assert len(operator_mails) == 1
    assert identity.email in operator_mails[0].text

    html = (await platform.get(resp.headers["location"], headers=EN)).text
    assert "We have your request and will email you an invoice." in html
    assert 'role="status" data-persistent' in html  # F-BE-011
    assert "data-continue-requested" in html
    assert "the portal stays on at least until" in html
    assert "Ask for an invoice" not in html

    # The operator saving the subscription closes the request.
    platform.cookies.clear()
    await _login_root(platform, owner_engine)
    page = (await platform.get(f"/platform/admin/tenants/{tenant.id}/subscription")).text
    assert "data-continue-requested" in page
    await platform.post(
        f"/platform/admin/tenants/{tenant.id}/subscription",
        data={
            "quick_action": "set_active",
            "active_until": (NOW + timedelta(days=90)).date().isoformat(),
        },
        follow_redirects=False,
    )
    sub = await _sub(owner_engine, tenant.id)
    assert (sub.status, sub.continue_requested_at) == ("active", None)


async def test_cancelling_withdraws_the_request(platform, owner_engine, offline_checkout) -> None:
    end = NOW + timedelta(days=5)
    tenant, _, identity = await _seed(
        owner_engine, trial_ends_at=end, current_period_end=end, continue_requested_at=NOW
    )
    await _login(platform, identity.email)
    await platform.post("/platform/billing/cancel-subscription", follow_redirects=False)
    sub = await _sub(owner_engine, tenant.id)
    assert (sub.status, sub.continue_requested_at) == ("canceled", None)


# ============================================================== F-BIZ-008


async def test_agreed_price_is_editable_shown_and_counted(
    platform, owner_engine, offline_checkout
) -> None:
    tenant, _, identity = await _seed(
        owner_engine,
        status="active",
        current_period_end=NOW + timedelta(days=60),
        status_changed_at=NOW,
    )
    await _login_root(platform, owner_engine)
    url = f"/platform/admin/tenants/{tenant.id}/subscription"
    form = {
        "plan_code": "starter",
        "trial_ends_at": "",
        "current_period_end": (NOW + timedelta(days=60)).date().isoformat(),
    }
    await platform.post(url, data={**form, "agreed_price": "271,50"}, follow_redirects=False)
    assert (await _sub(owner_engine, tenant.id)).agreed_price_cents == 27150
    dashboard = (await platform.get("/platform/admin/dashboard", headers=EN)).text
    assert "271" in dashboard

    for bad in ("abc", "-5", "99999999999"):
        resp = await platform.post(url, data={**form, "agreed_price": bad}, follow_redirects=False)
        assert "error=" in resp.headers["location"]
    # A quick action does not touch the price, an emptied field clears it.
    until = (NOW + timedelta(days=90)).date().isoformat()
    await platform.post(
        url, data={"quick_action": "set_active", "active_until": until}, follow_redirects=False
    )
    assert (await _sub(owner_engine, tenant.id)).agreed_price_cents == 27150

    platform.cookies.clear()
    await _login(platform, identity.email)
    html = (await platform.get("/platform/billing", headers=EN)).text
    assert "data-agreed-price" in html
    assert "Your agreed price:" in html

    platform.cookies.clear()
    await _login(platform, "root@platform.example", "rootpass")
    await platform.post(url, data={**form, "agreed_price": ""}, follow_redirects=False)
    assert (await _sub(owner_engine, tenant.id)).agreed_price_cents is None


# ============================================================== F-SEC-003


async def _change(owner_engine, user: User, new: str) -> None:
    credential_hooks.set_user_password_listener(on_user_password_changed)
    async with _sm(owner_engine)() as s, s.begin():
        row = (await s.execute(select(User).where(User.id == user.id))).scalar_one()
        await change_user_password(s, user=row, current_password=SECRET, new_password=new)


async def test_portal_password_change_reaches_the_platform_login(platform, owner_engine) -> None:
    _, user, identity = await _seed(owner_engine)
    await _login(platform, identity.email)
    assert (await platform.get("/platform/billing", follow_redirects=False)).status_code == 200

    await _change(owner_engine, user, "a-brand-new-password")
    # Open platform sessions end …
    assert (await platform.get("/platform/billing", follow_redirects=False)).status_code != 200
    # … the old password is dead, the new one works.
    resp = await platform.post(
        "/platform/login",
        data={"email": identity.email, "password": SECRET},
        follow_redirects=False,
    )
    assert resp.status_code != 303
    await _login(platform, identity.email, "a-brand-new-password")


async def test_change_keeps_a_separate_platform_password(platform, owner_engine) -> None:
    _, user, identity = await _seed(owner_engine)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE platform_identities SET password_hash = :h WHERE id = :i"),
            {"h": hash_password("different-platform-pass"), "i": identity.id},
        )
    await _change(owner_engine, user, "a-brand-new-password")
    after = await _identity(owner_engine, identity.id)
    assert verify_password("different-platform-pass", after.password_hash)
    assert after.session_version == identity.session_version + 1


async def _reset(owner_engine, tenant, user, new: str) -> None:
    credential_hooks.set_user_password_listener(on_user_password_changed)
    async with _sm(owner_engine)() as s, s.begin():
        row = (await s.execute(select(User).where(User.id == user.id))).scalar_one()
        await reset_password_with_token(
            s,
            tenant_id=tenant.id,
            principal_type="user",
            principal_id=row.id,
            new_password=new,
            token_session_version=row.session_version,
        )


async def test_reset_syncs_only_for_the_identitys_own_address(platform, owner_engine) -> None:
    tenant, user, identity = await _seed(owner_engine)
    await _reset(owner_engine, tenant, user, "reset-password-1")
    after = await _identity(owner_engine, identity.id)
    assert verify_password("reset-password-1", after.password_hash)

    # The tenant's user row has another address: whoever reads that mailbox
    # has not proved they own the identity and its other portals.
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET email = 'someone@else.example' WHERE id = :i"), {"i": user.id}
        )
    await _reset(owner_engine, tenant, user, "reset-password-2")
    last = await _identity(owner_engine, identity.id)
    assert verify_password("reset-password-1", last.password_hash)
    assert last.session_version == after.session_version + 1


async def test_support_link_never_passes_a_password_on(platform, owner_engine) -> None:
    _, user, identity = await _seed(owner_engine)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE platform_tenant_memberships SET access_type = 'support'"),
        )
    await _change(owner_engine, user, "a-brand-new-password")
    after = await _identity(owner_engine, identity.id)
    assert verify_password(SECRET, after.password_hash)
    assert after.session_version == identity.session_version


# ================================================== F-SEC-006 / 008 / 011


async def test_gdpr_erase_ignores_an_admin_who_never_accepted(platform, owner_engine) -> None:
    tenant, _, identity = await _seed(owner_engine)
    async with _sm(owner_engine)() as s, s.begin():
        s.add(
            User(
                id=uuid4(),
                tenant_id=tenant.id,
                email="invited@x.example",
                full_name="Invited",
                role=UserRole.TENANT_ADMIN,
                password_hash=None,
            )
        )
    await _login(platform, identity.email)
    resp = await platform.post(
        "/platform/profile/delete",
        data={"password": SECRET},
        follow_redirects=False,
    )
    assert "error=" in resp.headers["location"]
    async with owner_engine.connect() as conn:
        still = (
            await conn.execute(
                text("SELECT count(*) FROM users WHERE email = :e AND is_active"),
                {"e": identity.email},
            )
        ).scalar_one()
    assert still == 1  # the only working admin was not erased


async def test_disabled_account_is_only_revealed_with_the_password(
    platform, owner_engine, monkeypatch
) -> None:
    from app.platform import service

    _, _, identity = await _seed(owner_engine)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE platform_identities SET is_active = false WHERE id = :i"),
            {"i": identity.id},
        )
    checks = []
    real = service.verify_password
    monkeypatch.setattr(service, "verify_password", lambda p, h: checks.append(h) or real(p, h))
    monkeypatch.setattr(service, "dummy_verify", lambda p: checks.append("dummy"))
    async with _sm(owner_engine)() as s:
        with pytest.raises(InvalidCredentials):
            await authenticate_identity(s, email=identity.email, password="wrong-password")
        with pytest.raises(AccountDisabled):
            await authenticate_identity(s, email=identity.email, password=SECRET)
        with pytest.raises(InvalidCredentials):
            await authenticate_identity(s, email="nobody@x.example", password="whatever")
    assert len(checks) == 3  # an unknown address costs a hash check as well


async def test_operator_created_tenant_never_trusts_a_squatted_identity(
    platform, owner_engine
) -> None:
    """Somebody registered the owner's address first, never verified it."""
    other, _, squatted = await _seed(owner_engine, email="boss@victim.example")
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE platform_identities SET email_verified_at = NULL WHERE id = :i"),
            {"i": squatted.id},
        )
    async with _sm(owner_engine)() as s, s.begin():
        await create_tenant_with_owner(
            s,
            slug=f"new-{uuid4().hex[:8]}",
            name="New",
            owner_email="boss@victim.example",
            owner_full_name="Boss",
            owner_password="set-by-the-operator",
            pre_verified_identity=True,
        )
    after = await _identity(owner_engine, squatted.id)
    assert verify_password("set-by-the-operator", after.password_hash)
    assert not verify_password(SECRET, after.password_hash)
    assert after.session_version > squatted.session_version
    async with owner_engine.connect() as conn:
        active = (
            await conn.execute(
                text(
                    "SELECT tenant_id FROM platform_tenant_memberships "
                    "WHERE identity_id = :i AND is_active"
                ),
                {"i": squatted.id},
            )
        ).scalars()
        assert other.id not in list(active)


# ============================================================== F-SEC-010


async def test_billing_pages_show_only_text_the_server_signed(platform, owner_engine) -> None:
    _, _, identity = await _seed(owner_engine)
    await _login(platform, identity.email)
    fake = "Our bank account has changed"
    for path in ("/platform/billing", "/platform/billing/details"):
        for param in ("notice", "error"):
            html = (await platform.get(f"{path}?{param}={quote(fake)}")).text
            assert fake not in html
    # The server's own message still arrives.
    resp = await platform.post(
        "/platform/billing/details",
        data={"billing_name": "A", "billing_ico": "1", "billing_address": "B"},
        follow_redirects=False,
    )
    location = resp.headers["location"]
    assert "error" in parse_qs(urlsplit(location).query)
    assert "IČO musí být přesně 8 číslic." in (await platform.get(location)).text


# ============================================================== F-BE-007


async def test_expired_switch_link_leads_back_to_the_portal_list(platform, owner_engine) -> None:
    _, _, identity = await _seed(owner_engine)
    tenant2, _, _ = await _seed(owner_engine, email=identity.email)
    await _login(platform, identity.email)
    resp = await platform.get(
        "/platform/complete-switch?token=garbage",
        headers={"X-Tenant-Slug": tenant2.slug},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"].endswith("/platform/select-tenant?expired=1")
    html = (await platform.get("/platform/select-tenant?expired=1", headers=EN)).text
    assert "The link to the portal has expired" in html


async def test_support_access_to_a_deactivated_tenant_is_a_flash(platform, owner_engine) -> None:
    tenant, _, _ = await _seed(owner_engine)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE tenants SET is_active = false WHERE id = :t"), {"t": tenant.id}
        )
    await _login_root(platform, owner_engine)
    resp = await platform.post(
        f"/platform/admin/tenants/{tenant.id}/support-access", follow_redirects=False
    )
    assert resp.status_code == 303
    assert resp.headers["location"].startswith("/platform/admin/tenants?error=")
    resp = await platform.post(
        f"/platform/admin/tenants/{uuid4()}/support-access", follow_redirects=False
    )
    assert resp.status_code == 404
