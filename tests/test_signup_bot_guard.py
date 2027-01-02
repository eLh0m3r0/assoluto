"""Bots on /platform/signup: the timing guard and the cleanup of what got in."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

import pytest
import respx
from httpx import ConnectTimeout, Response
from sqlalchemy import text

from app.security import form_timing, turnstile
from app.security.form_timing import check_stamp, issue_stamp
from tests.signup_helper import make_unverified, sign_up
from tests.test_signup import signup_client  # noqa: F401  (fixture)

SECRET = "test-secret-key"
SINCE = date(2026, 8, 1)


def _stamp(monkeypatch, age: float) -> str:
    """A stamp from a page rendered ``age`` seconds ago."""
    real = form_timing.time
    with monkeypatch.context() as m:
        m.setattr(form_timing, "time", lambda: real() - age)
        return issue_stamp(SECRET)


# ------------------------------------------------------------------- stamp


def test_stamp_verdicts(monkeypatch) -> None:
    assert check_stamp(SECRET, _stamp(monkeypatch, 1), 5).verdict == "too_fast"
    slow = check_stamp(SECRET, _stamp(monkeypatch, 30), 5)
    assert slow.verdict == "ok" and slow.seconds == pytest.approx(30, abs=1)
    for bad in ("", "nonsense", issue_stamp("another-secret")):
        assert check_stamp(SECRET, bad, 5).verdict == "missing"


def test_old_stamp_expires(monkeypatch) -> None:
    stamp = issue_stamp(SECRET)
    monkeypatch.setattr(form_timing, "MAX_AGE_SECONDS", -1)
    assert check_stamp(SECRET, stamp, 5).verdict == "expired"
    assert check_stamp(SECRET, stamp, 0).verdict == "ok"


def test_zero_switches_the_check_off() -> None:
    assert check_stamp(SECRET, "", 0).verdict == "ok"
    assert check_stamp(SECRET, issue_stamp(SECRET), 0).verdict == "ok"


# ------------------------------------------------------------------- route


def _form(**extra: str) -> dict[str, str]:
    return {
        "company_name": "Dílna Novák",
        "slug": "dilna-novak",
        "owner_email": "novak@dilna-novak.cz",
        "plan": "pro",
        **extra,
    }


def _field(html: str) -> str:
    match = re.search(r'name="form_stamp" value="([^"]*)"', html)
    assert match and match.group(1)
    return match.group(1)


async def _pending(owner_engine) -> int:
    async with owner_engine.connect() as conn:
        return (
            await conn.execute(text("SELECT count(*) FROM platform_pending_signups"))
        ).scalar_one()


@pytest.mark.postgres
async def test_instant_signup_is_refused_and_mails_nothing(
    settings,
    signup_client,  # noqa: F811
    owner_engine,
) -> None:
    settings.signup_min_fill_seconds = 5
    client, capture = signup_client
    stamp = _field((await client.get("/platform/signup?plan=pro")).text)

    resp = await client.post(
        "/platform/signup", data=_form(form_stamp=stamp), follow_redirects=False
    )

    assert resp.status_code == 400
    assert 'role="alert"' in resp.text
    assert capture.outbox == []
    assert await _pending(owner_engine) == 0
    # A person wrongly caught keeps what they typed, the plan and the clock.
    assert 'value="novak@dilna-novak.cz"' in resp.text
    assert 'data-selected-plan="pro"' in resp.text
    assert _field(resp.text) == stamp


@pytest.mark.postgres
async def test_second_try_of_a_person_goes_through(
    settings,
    signup_client,  # noqa: F811
    owner_engine,
    monkeypatch,
) -> None:
    settings.signup_min_fill_seconds = 5
    client, capture = signup_client

    # A page opened before the deploy has no stamp: refused once, new stamp.
    first = await client.post("/platform/signup", data=_form(), follow_redirects=False)
    assert first.status_code == 400
    stamp = _field(first.text)

    real = form_timing.time
    monkeypatch.setattr(form_timing, "time", lambda: real() + 6)
    second = await client.post(
        "/platform/signup", data=_form(form_stamp=stamp), follow_redirects=False
    )
    assert second.status_code == 303, second.text
    assert len(capture.outbox) == 1
    assert await _pending(owner_engine) == 1


# --------------------------------------------------------------- turnstile


@pytest.fixture
def turnstile_on(settings):
    settings.turnstile_site_key = "site-key-1"
    settings.turnstile_secret_key = "secret-key-1"
    settings.platform_operator_email = "team@assoluto.eu"


@pytest.mark.postgres
async def test_page_admits_cloudflare_only_with_keys(
    settings,
    signup_client,  # noqa: F811
) -> None:
    client, _ = signup_client
    page = await client.get("/platform/signup")
    assert "cloudflare" not in page.text + page.headers["content-security-policy"]

    settings.turnstile_site_key, settings.turnstile_secret_key = "site-key-1", "secret-key-1"
    page = await client.get("/platform/signup")
    assert 'data-sitekey="site-key-1"' in page.text and "secret-key-1" not in page.text
    csp = page.headers["content-security-policy"]
    assert "script-src 'self' https://challenges.cloudflare.com;" in csp
    assert "frame-src https://challenges.cloudflare.com;" in csp
    assert "form-action 'self'" in csp and "object-src 'none'" in csp
    # Every other page keeps the strict policy.
    other = await client.get("/platform/login")
    assert "cloudflare" not in other.headers["content-security-policy"]


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("answer", "passes"),
    [
        (Response(200, json={"success": True, "error-codes": []}), True),
        (Response(200, json={"success": False, "error-codes": ["timeout-or-duplicate"]}), False),
        (Response(200, json={"success": False, "error-codes": ["invalid-input-response"]}), False),
        # Our own mistake or their outage must not close the signup.
        (Response(200, json={"success": False, "error-codes": ["invalid-input-secret"]}), True),
        (Response(502, text="bad gateway"), True),
        (ConnectTimeout("down"), True),
    ],
)
async def test_turnstile_answer_decides(
    turnstile_on,
    signup_client,  # noqa: F811
    owner_engine,
    answer,
    passes,
) -> None:
    client, capture = signup_client
    with respx.mock(assert_all_called=True) as router:
        route = router.post(turnstile.VERIFY_URL)
        if isinstance(answer, Exception):
            route.mock(side_effect=answer)
        else:
            route.mock(return_value=answer)
        resp = await client.post(
            "/platform/signup",
            data=_form(**{turnstile.FORM_FIELD: "token-from-the-widget"}),
            follow_redirects=False,
        )
        sent = route.calls.last.request.content.decode()
    assert sent == "secret=secret-key-1&response=token-from-the-widget"
    assert resp.status_code == (303 if passes else 400)
    assert await _pending(owner_engine) == len(capture.outbox) == int(passes)
    if not passes:
        assert "team@assoluto.eu" in resp.text and 'value="novak@dilna-novak.cz"' in resp.text


@pytest.mark.postgres
async def test_missing_turnstile_token_is_refused_without_asking(
    turnstile_on,
    signup_client,  # noqa: F811
    owner_engine,
) -> None:
    client, capture = signup_client
    with respx.mock(assert_all_called=False) as router:
        route = router.post(turnstile.VERIFY_URL)
        resp = await client.post("/platform/signup", data=_form(), follow_redirects=False)
        assert not route.called
    assert resp.status_code == 400 and capture.outbox == []
    assert await _pending(owner_engine) == 0


@pytest.mark.postgres
async def test_privacy_page_names_cloudflare_only_when_used(
    settings,
    signup_client,  # noqa: F811
) -> None:
    client, _ = signup_client
    settings.platform_operator_name = "Jan Novák"
    settings.platform_operator_ico = "12345678"
    settings.platform_operator_address = "Dílenská 1, Děčín"
    page = (await client.get("/privacy")).text
    assert 'data-subprocessor="Cloudflare' not in page and "Turnstile" in page  # announced
    settings.turnstile_site_key, settings.turnstile_secret_key = "a", "b"
    assert 'data-subprocessor="Cloudflare, Inc."' in (await client.get("/privacy")).text
    assert "challenges.cloudflare.com" in (await client.get("/cookies")).text
    assert "Cloudflare" not in (await client.get("/dpa")).text


# ----------------------------------------------------------------- cleanup


async def _signup(client, owner_engine, slug: str) -> None:
    """A signup from before January 2027: portal at once, never confirmed."""
    email = f"{slug}@{slug}.cz"
    await sign_up(
        client,
        data=_form(
            slug=slug,
            company_name=slug,
            owner_email=email,
            password="correct-horse-battery-staple",
        ),
    )
    await make_unverified(owner_engine, email)
    client.cookies.clear()


async def _exec(owner_engine, sql: str, **params) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(text(sql), params)


async def _left(owner_engine) -> tuple[set[str], set[str]]:
    async with owner_engine.connect() as conn:
        tenants = (await conn.execute(text("SELECT slug FROM tenants"))).scalars()
        people = (await conn.execute(text("SELECT email FROM platform_identities"))).scalars()
        return set(tenants), {p.split("@")[0] for p in people}


@pytest.mark.postgres
async def test_cleanup_takes_only_signups_nobody_used(
    signup_client,  # noqa: F811
    owner_engine,
) -> None:
    from app.platform.signup_cleanup import CleanupRefused, purge_unverified_signups

    client, _ = signup_client
    for slug in (
        "bot-one",
        "bot-emptied",
        "verified",
        "signed-in",
        "has-client",
        "paying",
        "older",
    ):
        await _signup(client, owner_engine, slug)
    # A portal that did not come from this signup, e.g. made by an operator.
    await _exec(
        owner_engine,
        "UPDATE tenants SET created_at = created_at - interval '1 day' WHERE slug = 'older'",
    )
    await _exec(
        owner_engine,
        "UPDATE platform_identities SET email_verified_at = now() WHERE email LIKE 'verified@%'",
    )
    await _exec(
        owner_engine, "UPDATE users SET last_login_at = now() WHERE email LIKE 'signed-in@%'"
    )
    await _exec(
        owner_engine,
        "INSERT INTO customers (id, tenant_id, name) "
        "SELECT gen_random_uuid(), id, 'Klient' FROM tenants WHERE slug = 'has-client'",
    )
    await _exec(
        owner_engine,
        "UPDATE platform_subscriptions SET status = 'active' "
        "WHERE tenant_id = (SELECT id FROM tenants WHERE slug = 'paying')",
    )
    # What the retention job leaves of a portal: the row, no user, no membership.
    for table in ("platform_tenant_memberships", "users"):
        await _exec(
            owner_engine,
            f"DELETE FROM {table} WHERE tenant_id = "
            "(SELECT id FROM tenants WHERE slug = 'bot-emptied')",
        )

    everything = await _left(owner_engine)
    fresh = await purge_unverified_signups(owner_engine, since=SINCE)
    assert fresh.signups == [] and fresh.skipped == []  # younger than 14 days

    later = datetime.now(UTC) + timedelta(days=15)
    dry = await purge_unverified_signups(owner_engine, since=SINCE, now=later)
    assert sorted(s.slugs[0] for s in dry.signups) == ["bot-emptied", "bot-one"]
    assert sorted(s.slugs[0] for s in dry.skipped) == ["has-client", "older", "paying", "signed-in"]
    assert not dry.deleted and await _left(owner_engine) == everything

    with pytest.raises(CleanupRefused):
        await purge_unverified_signups(owner_engine, since=SINCE, confirm=1, now=later)
    assert await _left(owner_engine) == everything

    done = await purge_unverified_signups(owner_engine, since=SINCE, confirm=2, now=later)
    assert done.deleted
    kept = {"verified", "signed-in", "has-client", "paying", "older"}
    assert await _left(owner_engine) == (kept, kept)


@pytest.mark.postgres
async def test_cleanup_respects_since(signup_client, owner_engine) -> None:  # noqa: F811
    from app.platform.signup_cleanup import purge_unverified_signups

    client, _ = signup_client
    await _signup(client, owner_engine, "bot-one")
    later = datetime.now(UTC) + timedelta(days=15)
    after = (datetime.now(UTC) + timedelta(days=1)).date()
    assert (await purge_unverified_signups(owner_engine, since=after, now=later)).signups == []
