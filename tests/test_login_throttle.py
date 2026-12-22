"""Per-account login limit and equal login timing (F-LIVE-004, F-SEC-008)."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.enums import UserRole
from app.models.user import User
from app.security import login_throttle
from app.security.passwords import hash_password
from tests.test_platform import platform_client, platform_settings  # noqa: F401

PASSWORD = "correct-horse-battery"
OWNER = "owner@4mex.cz"


@pytest.fixture
def from_ip(monkeypatch):
    """Pretend that requests come from a given address."""
    current = {"ip": "198.51.100.1"}
    monkeypatch.setattr("app.security.rate_limit._client_ip", lambda request: current["ip"])

    def use(ip: str) -> None:
        current["ip"] = ip

    return use


@pytest.fixture
async def owner(owner_engine, demo_tenant) -> User:
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session, session.begin():
        user = User(
            tenant_id=demo_tenant.id,
            email=OWNER,
            full_name="Owner",
            role=UserRole.TENANT_ADMIN,
            password_hash=hash_password(PASSWORD),
        )
        session.add(user)
    return user


async def _attempt(client, email: str, password: str):
    client.cookies.delete("sme_portal_session")
    return await client.post("/auth/login", data={"email": email, "password": password})


async def _guess_from_many_addresses(client, from_ip, email: str) -> list[int]:
    codes = []
    for i in range(login_throttle.MAX_ATTEMPTS + 2):
        from_ip(f"203.0.113.{i}")
        codes.append((await _attempt(client, email, f"guess-{i}")).status_code)
    return codes


@pytest.mark.postgres
async def test_guessing_from_many_addresses_is_stopped(tenant_client, owner, from_ip) -> None:
    codes = await _guess_from_many_addresses(tenant_client, from_ip, OWNER)
    assert codes[: login_throttle.MAX_ATTEMPTS] == [401] * login_throttle.MAX_ATTEMPTS
    assert codes[login_throttle.MAX_ATTEMPTS :] == [429, 429]
    # Even the right password is not looked at from an unknown address…
    from_ip("203.0.113.200")
    refused = await _attempt(tenant_client, OWNER, PASSWORD)
    assert refused.status_code == 429
    assert "/auth/password-reset" in refused.text  # …and the page offers the way out.
    # A neighbour's account is unaffected.
    assert (await _attempt(tenant_client, "someone@4mex.cz", "x")).status_code == 401


@pytest.mark.postgres
async def test_unknown_account_gets_the_same_answers(tenant_client, owner, from_ip) -> None:
    known = await _guess_from_many_addresses(tenant_client, from_ip, OWNER)
    unknown = await _guess_from_many_addresses(tenant_client, from_ip, "nobody@4mex.cz")
    assert known == unknown


@pytest.mark.postgres
async def test_owner_is_not_locked_out_at_a_known_address(tenant_client, owner, from_ip) -> None:
    from_ip("198.51.100.7")
    assert (await _attempt(tenant_client, OWNER, PASSWORD)).status_code == 303
    await _guess_from_many_addresses(tenant_client, from_ip, OWNER)
    from_ip("198.51.100.7")
    assert (await _attempt(tenant_client, OWNER, PASSWORD)).status_code == 303


@pytest.mark.postgres
async def test_password_reset_lets_the_owner_back_in(
    tenant_client, owner, settings, from_ip
) -> None:
    from app.services.auth_service import create_password_reset_token

    await _guess_from_many_addresses(tenant_client, from_ip, OWNER)
    from_ip("198.51.100.8")
    assert (await _attempt(tenant_client, OWNER, PASSWORD)).status_code == 429

    token = create_password_reset_token(
        settings.app_secret_key,
        tenant_id=owner.tenant_id,
        principal_type="user",
        principal_id=owner.id,
        session_version=owner.session_version,
    )
    new = "brand-New-battery-77"
    resp = await tenant_client.post(
        "/auth/password-reset/confirm",
        data={"token": token, "password": new, "password_confirm": new},
    )
    assert resp.status_code == 303, resp.text
    assert (await _attempt(tenant_client, OWNER, new)).status_code == 303
    # Only that address: the guesser stays out.
    from_ip("203.0.113.50")
    assert (await _attempt(tenant_client, OWNER, new)).status_code == 429


def test_limit_expires_by_itself(monkeypatch) -> None:
    now = [1000.0]
    monkeypatch.setattr("app.security.email_throttle.monotonic", lambda: now[0])
    key = login_throttle.account_key("t", "A@b.cz ")
    assert key == login_throttle.account_key("t", "a@B.cz")
    assert all(login_throttle.attempt_allowed(key, "1") for _ in range(login_throttle.MAX_ATTEMPTS))
    assert not login_throttle.attempt_allowed(key, "2")
    now[0] += login_throttle.WINDOW_SECONDS + 1
    assert login_throttle.attempt_allowed(key, "3")


@pytest.mark.postgres
@pytest.mark.parametrize("email", ["nobody@4mex.cz", "invited@4mex.cz", OWNER])
async def test_a_failed_login_always_costs_one_password_check(
    tenant_client, owner, owner_engine, monkeypatch, email
) -> None:
    """Counted instead of timed: a missing check is what made it faster."""
    from app.security import passwords

    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session, session.begin():
        session.add(
            User(
                tenant_id=owner.tenant_id,
                email="invited@4mex.cz",
                full_name="No password yet",
                role=UserRole.TENANT_STAFF,
                password_hash=None,
            )
        )
    passwords.dummy_verify("warm the cached hash")
    checks = []
    real = passwords._hasher

    class Counting:
        def verify(self, stored, given):
            checks.append(stored[:9])
            return real.verify(stored, given)

        def __getattr__(self, name):
            return getattr(real, name)

    monkeypatch.setattr(passwords, "_hasher", Counting())
    assert (await _attempt(tenant_client, email, "wrong")).status_code == 401
    assert checks == ["$argon2id"]


@pytest.mark.postgres
async def test_platform_login_has_the_same_limit(
    platform_client,  # noqa: F811
    owner_engine,
    monkeypatch,
) -> None:
    from datetime import UTC, datetime

    from app.platform.models import Identity

    ip = {"now": "198.51.100.1"}
    monkeypatch.setattr(
        "app.platform.routers.platform_auth.real_client_ip", lambda request: ip["now"]
    )
    sm = async_sessionmaker(owner_engine, expire_on_commit=False)
    async with sm() as session, session.begin():
        session.add(
            Identity(
                email=OWNER,
                full_name="Owner",
                password_hash=hash_password(PASSWORD),
                email_verified_at=datetime.now(UTC),
            )
        )

    async def attempt(password: str, address: str) -> int:
        ip["now"] = address
        platform_client.cookies.clear()
        resp = await platform_client.post(
            "/platform/login",
            data={"email": OWNER, "password": password},
            follow_redirects=False,
        )
        return resp.status_code

    assert await attempt(PASSWORD, "198.51.100.1") == 303  # a known address from now on
    codes = [
        await attempt(f"guess-{i}", f"203.0.113.{i}") for i in range(login_throttle.MAX_ATTEMPTS)
    ]
    assert codes[: login_throttle.MAX_ATTEMPTS - 1] == [401] * (login_throttle.MAX_ATTEMPTS - 1)
    assert await attempt(PASSWORD, "203.0.113.200") == 429
    assert await attempt(PASSWORD, "198.51.100.1") == 303
