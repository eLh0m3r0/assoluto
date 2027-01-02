"""Sign up the way a person does: the form, then the link from the mail."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from httpx import AsyncClient, Response
from sqlalchemy import text

from app.config import get_settings
from app.security.tokens import TokenPurpose, create_token, verify_token

SECOND_STEP = ("password", "owner_full_name", "terms_accepted")


async def request_signup(client: AsyncClient, data: dict[str, str]) -> str:
    """Send the form; return the token the mailed link would carry."""
    form = {k: v for k, v in data.items() if k not in SECOND_STEP}
    resp = await client.post("/platform/signup", data=form, follow_redirects=False)
    assert resp.status_code == 303, resp.text
    sent = parse_qs(urlsplit(resp.headers["location"]).query)["token"][0]
    secret = get_settings().app_secret_key
    payload = verify_token(secret, TokenPurpose.SIGNUP_SENT, sent, 60)
    return create_token(secret, TokenPurpose.SIGNUP_COMPLETE, payload)


async def sign_up(client: AsyncClient, *, data: dict[str, str]) -> Response:
    """Both steps. The client ends up signed in, as in a browser."""
    token = await request_signup(client, data)
    resp = await client.post(
        "/platform/signup/complete",
        data={
            "token": token,
            "full_name": data.get("owner_full_name", ""),
            "password": data["password"],
            "terms_accepted": "1",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303, resp.text
    return resp


async def make_unverified(owner_engine, email: str) -> None:
    """An account from before January 2027, when the form created it at once."""
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE platform_identities SET email_verified_at = NULL WHERE email = :e"),
            {"e": email},
        )
