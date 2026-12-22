"""Signed flash messages for the billing pages (F-SEC-010).

``?notice=`` / ``?error=`` normally carry plain text (CLAUDE.md §9), so a
crafted link shows an attacker's sentence in the application's own alert
box. On a page about payments that could announce "our bank account has
changed". Here the parameter holds a signed, short-lived token instead:
only text this server produced is ever displayed, everything else is
ignored. The parameter names stay, so ``app.js`` still removes them from
the address bar.
"""

from __future__ import annotations

from itsdangerous import BadSignature, URLSafeTimedSerializer

MAX_AGE_SECONDS = 600


def _serializer(secret_key: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret_key=secret_key, salt="platform-billing-flash")


def sign_flash(secret_key: str, message: str) -> str:
    return _serializer(secret_key).dumps(message)


def read_flash(secret_key: str, raw: str | None) -> str | None:
    """The message, or ``None`` when absent, forged or expired."""
    if not raw:
        return None
    try:
        message = _serializer(secret_key).loads(raw, max_age=MAX_AGE_SECONDS)
    except BadSignature:  # SignatureExpired is a subclass
        return None
    return message if isinstance(message, str) else None
