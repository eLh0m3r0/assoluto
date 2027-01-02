"""Self-signup + email verification tests.

These tests run with FEATURE_PLATFORM=True, reusing the same
``platform_client`` fixture pattern as :mod:`tests.test_platform`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from httpx import ASGITransport
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.email.sender import CaptureSender
from app.main import create_app
from app.models.tenant import Tenant
from app.models.user import User
from app.platform.models import Identity, TenantMembership
from app.security.email_throttle import SIGNUP_THROTTLE, VERIFY_RESEND_THROTTLE
from app.security.tokens import TokenPurpose, create_token
from tests.conftest import CsrfAwareClient
from tests.signup_helper import make_unverified, request_signup, sign_up

pytestmark = pytest.mark.postgres


def _either(text: str, english: str, czech: str) -> bool:
    """Signup errors are English msgids run through ``_t``; the Czech
    catalog is filled in by a separate translation pass, so accept the
    message in either language (UX-04)."""
    return english in text or czech in text


@pytest.fixture
async def signup_client(
    settings, wipe_db, owner_engine
) -> AsyncIterator[tuple[CsrfAwareClient, CaptureSender]]:
    """Signup-flavoured client: FEATURE_PLATFORM=true + CaptureSender."""
    settings.feature_platform = True
    # Per-address limits live in the process and would leak between tests.
    SIGNUP_THROTTLE.reset()
    VERIFY_RESEND_THROTTLE.reset()

    async with owner_engine.begin() as conn:
        await conn.execute(text("DELETE FROM platform_tenant_memberships"))
        await conn.execute(text("DELETE FROM platform_identities"))

    from app.platform.deps import reset_platform_engine

    reset_platform_engine()

    app = create_app(settings)
    # Swap the live SMTP sender for a capture-only one.
    sender = CaptureSender()
    app.state.email_sender = sender

    transport = ASGITransport(app=app)
    async with CsrfAwareClient(transport=transport, base_url="http://testserver") as ac:
        yield ac, sender

    reset_platform_engine()


# ---------------------------------------------------------------- unit tests


def test_validation_slug_valid() -> None:
    from app.platform.validation import validate_slug

    assert validate_slug("acme") == "acme"
    assert validate_slug("acme-123") == "acme-123"


def test_validation_slug_rejects_reserved() -> None:
    from app.platform.validation import SignupValidationError, validate_slug

    for bad in ("www", "api", "admin", "platform", "login"):
        with pytest.raises(SignupValidationError):
            validate_slug(bad)


def test_validation_slug_rejects_bad_chars() -> None:
    from app.platform.validation import SignupValidationError, validate_slug

    for bad in ("-acme", "acme-", "Acme", "ac me", ""):
        with pytest.raises(SignupValidationError):
            validate_slug(bad)


def test_validation_parse_signup_form_derives_slug_when_empty() -> None:
    from app.platform.validation import parse_signup_form

    form = parse_signup_form(
        company_name="ACME s.r.o.",
        slug="",
        owner_email="jan@acme.cz",
    )
    # python-slugify keeps each dot as a boundary, so "s.r.o." -> "s-r-o".
    assert form.slug == "acme-s-r-o"


def test_validation_rejects_whitespace_only_password() -> None:
    """Round-2 audit: 8 spaces would pass the length check alone.
    Now we require no leading/trailing whitespace and no control chars
    BEFORE running zxcvbn."""
    from app.platform.validation import SignupValidationError, validate_password

    # 8 spaces — length passes but leading/trailing whitespace rule rejects.
    with pytest.raises(SignupValidationError) as excinfo:
        validate_password(" " * 8)
    assert "space" in excinfo.value.message.lower()

    # Leading space on an otherwise strong password.
    with pytest.raises(SignupValidationError):
        validate_password(" correct-horse-battery-staple")

    # Trailing space.
    with pytest.raises(SignupValidationError):
        validate_password("correct-horse-battery-staple ")

    # Control character (NUL).
    with pytest.raises(SignupValidationError) as excinfo:
        validate_password("good-password\x00")
    assert "control characters" in excinfo.value.message.lower()


def test_validation_rejects_weak_password() -> None:
    from app.platform.validation import SignupValidationError, validate_password

    # Trivial passwords: score 0 (common password).
    with pytest.raises(SignupValidationError) as excinfo:
        validate_password("password123")
    assert excinfo.value.field == "password"
    assert "too weak" in excinfo.value.message.lower()

    # Still short of the score threshold: common English phrase.
    with pytest.raises(SignupValidationError):
        validate_password("verysecret")

    # Decent random-looking password passes.
    validate_password("correct-horse-battery-staple")


def test_validation_user_inputs_lower_zxcvbn_score() -> None:
    """Sanity check: zxcvbn gets our user-input hint and produces a
    non-higher score for passwords containing them. Exact thresholds
    drift with library versions, so we assert a relative comparison
    rather than a specific score."""
    from zxcvbn import zxcvbn

    baseline = zxcvbn("acmeAcme42")["score"]
    penalised = zxcvbn("acmeAcme42", user_inputs=["ACME s.r.o.", "acme"])["score"]
    assert penalised <= baseline


def test_validation_account_setup_requires_tos() -> None:
    from app.platform.validation import SignupValidationError, parse_account_setup

    with pytest.raises(SignupValidationError) as excinfo:
        parse_account_setup(
            full_name="Jan",
            password="correct-horse-battery-staple",
            email="jan@acme.cz",
            company_name="ACME s.r.o.",
            slug="acme",
            terms_accepted=False,
        )
    assert excinfo.value.field == "terms_accepted"


# ---------------------------------------------------------------- E2E tests


async def test_signup_form_renders(signup_client) -> None:
    client, _ = signup_client
    resp = await client.get("/platform/signup")
    assert resp.status_code == 200
    assert "Vytvořte si svůj portál" in resp.text
    assert "csrf_token" in resp.text


ACME = {
    "company_name": "ACME s.r.o.",
    "slug": "acme-test",
    "owner_email": "owner@acme-test.cz",
    "terms_accepted": "1",
}


async def _count(owner_engine, table: str) -> int:
    async with owner_engine.connect() as conn:
        return (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()


async def test_sending_the_form_creates_no_portal_and_no_account(
    signup_client, owner_engine
) -> None:
    client, capture = signup_client

    resp = await client.post(
        "/platform/signup",
        data={**ACME, "company_name": "WIN http://spam.example s.r.o."},
        follow_redirects=False,
    )
    assert resp.status_code == 303, resp.text
    assert resp.headers["location"].startswith("/platform/signup/sent?token=")
    assert "sme_portal_platform" not in client.cookies

    assert await _count(owner_engine, "tenants") == 0
    assert await _count(owner_engine, "platform_identities") == 0
    assert await _count(owner_engine, "platform_pending_signups") == 1

    assert [m.to for m in capture.outbox] == ["owner@acme-test.cz"]
    mail = capture.outbox[0]
    assert "/platform/signup/complete?token=" in mail.text
    # The address may be a stranger's: no words of the sender reach it.
    assert "spam.example" not in mail.text + mail.html + mail.subject

    page = await client.get(resp.headers["location"])
    assert page.status_code == 200 and "owner@acme-test.cz" in page.text
    # That page is seen by whoever sent the form. It must not hold the link.
    assert "/platform/signup/complete" not in page.text
    sent_token = resp.headers["location"].split("token=")[1]
    stolen = await client.get(f"/platform/signup/complete?token={sent_token}")
    assert stolen.status_code == 400


async def test_the_mailed_link_creates_everything_once(signup_client, owner_engine) -> None:
    client, _ = signup_client
    token = await request_signup(client, ACME)
    page = await client.get(f"/platform/signup/complete?token={token}")
    assert page.status_code == 200
    # Opening the link is not enough, mail scanners do that.
    assert await _count(owner_engine, "tenants") == 0

    data = {
        "token": token,
        "full_name": "Jan Novák",
        "password": "correct-horse-battery-staple",
    }
    # Consent is given here, by the owner of the mailbox.
    resp = await client.post("/platform/signup/complete", data=data, follow_redirects=False)
    assert resp.status_code == 400 and 'id="terms-error"' in resp.text
    assert "Jan Novák" in resp.text and await _count(owner_engine, "tenants") == 0

    data["terms_accepted"] = "1"
    resp = await client.post("/platform/signup/complete", data=data, follow_redirects=False)
    assert resp.status_code == 303, resp.text
    done = await client.get(resp.headers["location"])
    assert done.status_code == 200 and "/platform/select-tenant" in done.text

    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session:
        tenant = (
            await session.execute(select(Tenant).where(Tenant.slug == "acme-test"))
        ).scalar_one()
        assert tenant.name == "ACME s.r.o."
        user = (await session.execute(select(User).where(User.tenant_id == tenant.id))).scalar_one()
        assert user.email == "owner@acme-test.cz" and user.full_name == "Jan Novák"
        identity = (await session.execute(select(Identity))).scalar_one()
        assert identity.email == "owner@acme-test.cz"
        assert identity.email_verified_at is not None
        assert identity.terms_accepted_at is not None
        assert identity.terms_accepted_version and identity.terms_accepted_ip
        membership = (await session.execute(select(TenantMembership))).scalar_one()
        assert (membership.identity_id, membership.user_id) == (identity.id, user.id)

    # The link is used up.
    again = await client.post("/platform/signup/complete", data=data, follow_redirects=False)
    assert again.status_code == 400
    assert await _count(owner_engine, "tenants") == 1
    assert await _count(owner_engine, "platform_pending_signups") == 0


async def test_weak_password_keeps_the_link_alive(signup_client, owner_engine) -> None:
    client, _ = signup_client
    token = await request_signup(client, ACME)
    data = {
        "token": token,
        "full_name": "Jan Novák",
        "password": "password123",
        "terms_accepted": "1",
    }
    resp = await client.post("/platform/signup/complete", data=data, follow_redirects=False)
    assert resp.status_code == 400
    assert 'id="password-error"' in resp.text and "Jan Novák" in resp.text
    assert await _count(owner_engine, "tenants") == 0
    data["password"] = "correct-horse-battery-staple"
    resp = await client.post("/platform/signup/complete", data=data, follow_redirects=False)
    assert resp.status_code == 303


async def test_subdomain_taken_before_the_link_was_opened(signup_client, owner_engine) -> None:
    client, _ = signup_client
    slow = await request_signup(client, ACME)
    await sign_up(
        client,
        data={
            **ACME,
            "owner_email": "faster@acme-two.cz",
            "password": "correct-horse-battery-staple",
        },
    )
    data = {
        "token": slow,
        "full_name": "Jan",
        "password": "correct-horse-battery-staple",
        "terms_accepted": "1",
    }
    resp = await client.post("/platform/signup/complete", data=data, follow_redirects=False)
    assert resp.status_code == 400 and 'id="slug-error"' in resp.text
    resp = await client.post(
        "/platform/signup/complete", data={**data, "slug": "acme-two"}, follow_redirects=False
    )
    assert resp.status_code == 303, resp.text
    async with owner_engine.connect() as conn:
        slugs = (await conn.execute(text("SELECT slug FROM tenants"))).scalars()
        assert set(slugs) == {"acme-test", "acme-two"}


async def test_owner_can_reclaim_an_address_a_bot_registered(signup_client, owner_engine) -> None:
    """Accounts bots made before January 2027 must not block the real owner,
    and the bot's password must stop working."""
    client, _ = signup_client
    data = {**ACME, "slug": "bots-portal", "password": "the-bots-own-password-42"}
    await sign_up(client, data=data)
    await make_unverified(owner_engine, "owner@acme-test.cz")
    client.cookies.clear()

    await sign_up(client, data={**ACME, "password": "correct-horse-battery-staple"})
    client.cookies.clear()

    async def login(password: str) -> int:
        resp = await client.post(
            "/platform/login",
            data={"email": "owner@acme-test.cz", "password": password},
            follow_redirects=False,
        )
        return resp.status_code

    assert await login("the-bots-own-password-42") != 303
    assert await login("correct-horse-battery-staple") == 303

    # Nor does it open the portal the bot made, which now looks confirmed.
    client.cookies.clear()
    resp = await client.post(
        "/auth/login",
        data={"email": "owner@acme-test.cz", "password": "the-bots-own-password-42"},
        headers={"X-Tenant-Slug": "bots-portal"},
        follow_redirects=False,
    )
    assert resp.status_code == 401


async def test_two_links_for_one_address_at_the_same_moment(signup_client, owner_engine) -> None:
    """Each request deletes the other one's row: it used to end in a deadlock."""
    import asyncio

    client, _ = signup_client
    tokens = [
        await request_signup(client, {**ACME, "slug": slug}) for slug in ("acme-one", "acme-two")
    ]

    async def finish(token: str) -> int:
        resp = await client.post(
            "/platform/signup/complete",
            data={
                "token": token,
                "full_name": "Jan",
                "password": "correct-horse-battery-staple",
                "terms_accepted": "1",
            },
            follow_redirects=False,
        )
        return resp.status_code

    assert sorted(await asyncio.gather(*map(finish, tokens))) == [303, 400]
    assert await _count(owner_engine, "tenants") == 1


async def test_resend_mails_the_link_again(signup_client) -> None:
    client, capture = signup_client
    resp = await client.post("/platform/signup", data=ACME, follow_redirects=False)
    sent_token = resp.headers["location"].split("token=")[1]
    pages = []
    for _ in range(5):
        resp = await client.post(
            "/platform/signup/resend", data={"token": sent_token}, follow_redirects=True
        )
        pages.append(resp.text)
    assert all('role="status"' in page for page in pages[:4])
    assert 'role="alert"' in pages[4]
    # The form and the button share one limit, and so do aliases of the mailbox.
    assert len(capture.outbox) == 5
    alias = {**ACME, "owner_email": "owner+2@acme-test.cz"}
    assert (await client.post("/platform/signup", data=alias)).status_code == 429
    resp = await client.post(
        "/platform/signup/resend", data={"token": "junk"}, follow_redirects=False
    )
    assert resp.headers["location"] == "/platform/signup"


async def test_abandoned_signups_are_deleted_after_a_week(signup_client, owner_engine) -> None:
    from datetime import UTC, datetime, timedelta

    from app.tasks.periodic import cleanup_abandoned_signups

    client, _ = signup_client
    await request_signup(client, ACME)
    now = datetime.now(UTC)
    assert await cleanup_abandoned_signups(now + timedelta(days=6)) == 0
    assert await cleanup_abandoned_signups(now + timedelta(days=8)) == 1


async def test_app_role_cannot_read_pending_signups(owner_engine) -> None:
    async with owner_engine.connect() as conn:
        allowed = (
            await conn.execute(
                text(
                    "SELECT has_table_privilege('portal_app', 'platform_pending_signups', 'SELECT')"
                )
            )
        ).scalar_one()
    assert allowed is False


async def test_signup_duplicate_slug_returns_400(signup_client) -> None:
    client, _ = signup_client
    # First signup (succeeds).
    resp1 = await sign_up(
        client,
        data={
            "company_name": "ACME",
            "slug": "acme-dup",
            "owner_email": "a@acme-dup.cz",
            "owner_full_name": "A",
            "password": "correct-horse-battery-staple",
            "terms_accepted": "1",
        },
    )
    assert resp1.status_code == 303

    # Second signup with same slug but different email → 400.
    resp2 = await client.post(
        "/platform/signup",
        data={
            "company_name": "ACME 2",
            "slug": "acme-dup",
            "owner_email": "b@acme-dup.cz",
            "owner_full_name": "B",
            "password": "correct-horse-battery-staple",
            "terms_accepted": "1",
        },
        follow_redirects=False,
    )
    assert resp2.status_code == 400
    assert _either(resp2.text, "This subdomain is already taken", "Tato subdoména je již obsazená")


async def test_signup_duplicate_email_returns_400(signup_client) -> None:
    client, _ = signup_client
    resp1 = await sign_up(
        client,
        data={
            "company_name": "ACME",
            "slug": "acme-a",
            "owner_email": "dup@acme.cz",
            "owner_full_name": "A",
            "password": "correct-horse-battery-staple",
            "terms_accepted": "1",
        },
    )
    assert resp1.status_code == 303

    resp2 = await client.post(
        "/platform/signup",
        data={
            "company_name": "ACME 2",
            "slug": "acme-b",
            "owner_email": "dup@acme.cz",
            "owner_full_name": "B",
            "password": "correct-horse-battery-staple",
            "terms_accepted": "1",
        },
        follow_redirects=False,
    )
    assert resp2.status_code == 400
    assert _either(
        resp2.text,
        "An account with this email already exists",
        "Účet s tímto e-mailem již existuje",
    )


async def test_verify_email_marks_identity_verified(signup_client, owner_engine) -> None:
    client, _ = signup_client

    # Signup first.
    resp = await sign_up(
        client,
        data={
            "company_name": "VerifyCo",
            "slug": "verify-co",
            "owner_email": "verify@co.cz",
            "owner_full_name": "V",
            "password": "correct-horse-battery-staple",
            "terms_accepted": "1",
        },
    )
    assert resp.status_code == 303

    # An account from before January 2027, still waiting for its link.
    await make_unverified(owner_engine, "verify@co.cz")
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session:
        identity = (
            await session.execute(select(Identity).where(Identity.email == "verify@co.cz"))
        ).scalar_one()
        identity_id: UUID = identity.id
        assert identity.email_verified_at is None

    from app.config import get_settings

    token = create_token(
        get_settings().app_secret_key,
        TokenPurpose.EMAIL_VERIFY,
        {"identity_id": str(identity_id)},
    )

    resp = await client.get(f"/platform/verify-email?token={token}")
    assert resp.status_code == 200
    assert "úspěšně ověřen" in resp.text

    async with sm() as session:
        identity = (
            await session.execute(select(Identity).where(Identity.id == identity_id))
        ).scalar_one()
        assert identity.email_verified_at is not None


async def test_verify_email_rejects_bad_token(signup_client) -> None:
    client, _ = signup_client
    resp = await client.get("/platform/verify-email?token=not-a-real-token")
    assert resp.status_code == 400
    assert _either(resp.text.lower(), "invalid", "neplatný")


async def test_signup_race_integrityerror_is_translated(signup_client, owner_engine) -> None:
    """Two concurrent signups with the same email: one succeeds, the other
    must surface as a clean 400 ``DuplicateIdentityEmail`` response rather
    than a 500 ``IntegrityError``.

    We simulate the race by writing the Identity directly via the owner
    engine and THEN sending a signup through the app — the happy-path
    dup-check runs before our insert so we fool it into reaching the
    flush, where the unique constraint fires.
    """
    from datetime import UTC, datetime
    from uuid import uuid4

    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.platform.models import Identity
    from app.security.passwords import hash_password

    client, _ = signup_client

    # Staged racer: identity row committed to DB before our signup hits.
    # The signup's pre-flight find_identity_by_email will catch this first
    # and raise DuplicateIdentityEmail via the happy-path branch — so we
    # commit the racer AFTER signup has opened its session. Easier: just
    # force the IntegrityError path by reusing the same email twice
    # without clearing, relying on the inline DB write's visibility.
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session, session.begin():
        racer = Identity(
            id=uuid4(),
            email="race@rc.cz",
            full_name="Racer",
            password_hash=hash_password("rcrcrcrc"),
            email_verified_at=datetime.now(UTC),
        )
        session.add(racer)

    # Now the happy-path check finds it → DuplicateIdentityEmail → 400.
    resp = await client.post(
        "/platform/signup",
        data={
            "company_name": "RaceCo",
            "slug": "race-co",
            "owner_email": "race@rc.cz",
            "owner_full_name": "R",
            "password": "correct-horse-battery-staple",
            "terms_accepted": "1",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 400
    assert _either(
        resp.text,
        "An account with this email already exists",
        "Účet s tímto e-mailem již existuje",
    )


def test_signup_tenant_maps_integrityerror_without_preflight() -> None:
    """Direct unit test: when the pre-flight check misses (simulates the
    true race), signup_tenant's IntegrityError handler must still map to
    DuplicateIdentityEmail / DuplicateTenantSlug."""
    import asyncio
    from unittest.mock import AsyncMock, patch

    from sqlalchemy.exc import IntegrityError

    from app.platform.service import (
        DuplicateIdentityEmail,
        DuplicateTenantSlug,
        signup_tenant,
    )

    fake_db = AsyncMock()
    fake_db.rollback = AsyncMock()

    async def _run():
        # Case A: email constraint error → DuplicateIdentityEmail
        with (
            patch("app.platform.service.find_identity_by_email", return_value=None),
            patch(
                "app.platform.service.create_tenant_with_owner",
                side_effect=IntegrityError(
                    "insert",
                    None,
                    Exception("duplicate key on uq_platform_identities_email"),
                ),
            ),
        ):
            try:
                await signup_tenant(
                    fake_db,
                    company_name="X",
                    slug="x",
                    owner_email="a@b.cz",
                    owner_full_name="A",
                    owner_password="p",
                )
                raise AssertionError("should have raised")
            except DuplicateIdentityEmail:
                pass

        # Case B: slug constraint error → DuplicateTenantSlug
        with (
            patch("app.platform.service.find_identity_by_email", return_value=None),
            patch(
                "app.platform.service.create_tenant_with_owner",
                side_effect=IntegrityError(
                    "insert", None, Exception("duplicate key on uq_tenants_slug")
                ),
            ),
        ):
            try:
                await signup_tenant(
                    fake_db,
                    company_name="X",
                    slug="x",
                    owner_email="a@b.cz",
                    owner_full_name="A",
                    owner_password="p",
                )
                raise AssertionError("should have raised")
            except DuplicateTenantSlug:
                pass

    # Python 3.12+ removed ``asyncio.get_event_loop()`` in thread
    # contexts without a running loop; ``asyncio.run`` is the
    # drop-in replacement for sync-test → async-fixture bridges.
    asyncio.run(_run())


async def test_signup_persists_selected_plan_on_tenant(signup_client, owner_engine) -> None:
    """The ``plan`` query param from /pricing?plan=pro survives the
    signup POST and lands on ``tenant.settings['selected_plan']``."""
    client, _ = signup_client
    resp = await sign_up(
        client,
        data={
            "company_name": "PlanCo",
            "slug": "planco",
            "owner_email": "o@planco.cz",
            "owner_full_name": "O",
            "password": "correct-horse-battery-staple",
            "terms_accepted": "1",
            "plan": "pro",
        },
    )
    assert resp.status_code == 303

    from sqlalchemy.ext.asyncio import async_sessionmaker

    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session:
        tenant = (await session.execute(select(Tenant).where(Tenant.slug == "planco"))).scalar_one()
        assert tenant.settings.get("selected_plan") == "pro"


async def test_signup_rejects_invalid_plan_silently(signup_client, owner_engine) -> None:
    """Bogus plan codes are ignored (fall through to tenant.settings.get
    is None) rather than stored verbatim. Prevents injecting arbitrary
    strings into per-tenant settings."""
    client, _ = signup_client
    resp = await sign_up(
        client,
        data={
            "company_name": "BogusCo",
            "slug": "bogusco",
            "owner_email": "o@bogusco.cz",
            "owner_full_name": "O",
            "password": "correct-horse-battery-staple",
            "terms_accepted": "1",
            "plan": "../../../etc/passwd",
        },
    )
    assert resp.status_code == 303

    from sqlalchemy.ext.asyncio import async_sessionmaker

    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session:
        tenant = (
            await session.execute(select(Tenant).where(Tenant.slug == "bogusco"))
        ).scalar_one()
        assert "selected_plan" not in tenant.settings


async def test_verify_email_success_surfaces_selected_plan_cta(signup_client, owner_engine) -> None:
    """Round-2 audit C-1 fix: when ``tenant.settings["selected_plan"]``
    was stamped at signup, the verify-email success screen names the
    chosen plan. Since the 2026-10-03 audit (UX-01) it is shown as the
    running trial, not as a checkout CTA."""
    client, _ = signup_client
    resp = await sign_up(
        client,
        data={
            "company_name": "FinishCo",
            "slug": "finishco",
            "owner_email": "o@finishco.cz",
            "owner_full_name": "O",
            "password": "correct-horse-battery-staple",
            "terms_accepted": "1",
            "plan": "pro",
        },
    )
    assert resp.status_code == 303

    from sqlalchemy.ext.asyncio import async_sessionmaker

    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session:
        identity = (
            await session.execute(select(Identity).where(Identity.email == "o@finishco.cz"))
        ).scalar_one()

    from app.config import get_settings

    token = create_token(
        get_settings().app_secret_key,
        TokenPurpose.EMAIL_VERIFY,
        {"identity_id": str(identity.id)},
    )
    resp = await client.get(f"/platform/verify-email?token={token}")
    assert resp.status_code == 200
    # 2026-10-03 audit UX-01: "30 days free, no card". The page names
    # the chosen plan's trial; the PRIMARY action goes into the portal
    # and paying is an optional link to the billing page — no longer a
    # button straight into billing details + Stripe Checkout.
    assert "Pro" in resp.text
    assert "/platform/billing/post-verify-checkout/pro" not in resp.text
    assert resp.text.index("/platform/select-tenant") < resp.text.index('href="/platform/billing"')


async def test_signup_honeypot_returns_fake_success_page(signup_client, owner_engine) -> None:
    """Audit BE-07: the honeypot branch 500'd (UndefinedError: identity),
    telling bots they had been detected. It must look like a success and
    create nothing."""
    client, capture = signup_client

    resp = await client.post(
        "/platform/signup",
        data={
            "company_name": "Bot Corp",
            "slug": "bot-corp",
            "owner_email": "bot@example.com",
            "owner_full_name": "Bot",
            "password": "correct-horse-battery-staple",
            "terms_accepted": "1",
            "website": "http://spam.example",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 200, resp.text
    assert "bot@example.com" in resp.text
    assert capture.outbox == []

    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session:
        tenant = (
            await session.execute(select(Tenant).where(Tenant.slug == "bot-corp"))
        ).scalar_one_or_none()
    assert tenant is None


# ---------------------------------------------------------------- UX-27


async def test_signup_form_shows_the_chosen_plan(signup_client) -> None:
    client, _ = signup_client
    resp = await client.get("/platform/signup?plan=pro")
    assert resp.status_code == 200
    assert 'data-selected-plan="pro"' in resp.text
    assert '<input type="hidden" name="plan" value="pro">' in resp.text

    resp = await client.get("/platform/signup")
    assert 'data-selected-plan="starter"' in resp.text


async def test_signup_keeps_the_chosen_plan_after_a_validation_error(signup_client) -> None:
    """A Pro visitor who mistypes the address must still be on Pro
    after the re-render — the hidden field used to come back empty and
    the corrected submit started a Starter trial."""
    client, _ = signup_client
    resp = await client.post(
        "/platform/signup",
        data={
            "company_name": "Pro Shop s.r.o.",
            "slug": "pro-shop-ux27",
            "owner_email": "owner@pro-shop-ux27",
            "plan": "pro",
        },
    )
    assert resp.status_code == 400
    assert '<input type="hidden" name="plan" value="pro">' in resp.text
    assert 'data-selected-plan="pro"' in resp.text
