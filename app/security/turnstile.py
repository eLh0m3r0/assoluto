"""Cloudflare Turnstile: is there a person behind the form?

The widget on the page gives the browser a token, usually without a click.
The token means nothing until Cloudflare confirms it here. Each one is valid
for five minutes and for one use.

If Cloudflare cannot be reached the form goes through: the e-mail link still
stands between the form and a portal, and an outage elsewhere must not close
our signup. The visitor's IP address is not sent from the server.
"""

from __future__ import annotations

import httpx

from app.logging import get_logger

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
FORM_FIELD = "cf-turnstile-response"
_TIMEOUT_SECONDS = 5.0
_MAX_TOKEN_CHARS = 2048

log = get_logger("app.security.turnstile")


async def verify(secret_key: str, token: str) -> bool:
    if not token or len(token) > _MAX_TOKEN_CHARS:
        return False
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            resp = await client.post(VERIFY_URL, data={"secret": secret_key, "response": token})
        result = resp.json()
        errors = list(result.get("error-codes") or [])
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        log.error("turnstile.unavailable", error_class=type(exc).__name__)
        return True
    if result.get("success") is True:
        return True
    # A wrong secret or a failure on their side is not the visitor's fault.
    if {"missing-input-secret", "invalid-input-secret", "internal-error"} & set(errors):
        log.error("turnstile.misconfigured", errors=errors)
        return True
    log.info("turnstile.refused", errors=errors)
    return False
