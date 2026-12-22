"""Per-account login throttle (audit 2026-12-22, F-LIVE-004).

The per-IP limit on the login routes does nothing against somebody who
guesses one person's password from many addresses. This counts attempts
per *account* as well: after :data:`MAX_ATTEMPTS` in
:data:`WINDOW_SECONDS` further attempts are refused without looking at
the password.

A plain account lock would hand strangers a way to keep the owner out,
so there are two ways past it:

* an address the account has signed in from before is not subject to the
  account limit (the per-IP limit still applies to it);
* completing a password reset marks the owner's address as known.

Attempts are counted before the account is looked up, and the refusal
reads the same whether or not the address exists.

State is in-process like the other throttles (single uvicorn worker); a
restart forgets it, which only ever makes the throttle more lenient.
"""

from __future__ import annotations

from collections import OrderedDict
from threading import Lock
from time import monotonic

from app.security.email_throttle import EmailThrottle

MAX_ATTEMPTS = 10
WINDOW_SECONDS = 15 * 60

#: How long, and for how many accounts, sign-in addresses are remembered.
_KNOWN_TTL_SECONDS = 30 * 24 * 60 * 60
_KNOWN_MAX_ACCOUNTS = 10_000
_KNOWN_MAX_IPS = 20

_attempts = EmailThrottle(max_attempts=MAX_ATTEMPTS, window_seconds=WINDOW_SECONDS)
_known: OrderedDict[str, OrderedDict[str, float]] = OrderedDict()
_lock = Lock()


def account_key(scope: str, email: str) -> str:
    """``scope`` is the tenant id, or ``"platform"`` for /platform/login."""
    return f"{scope}|{(email or '').strip().lower()}"


def attempt_allowed(key: str, ip: str) -> bool:
    """Record one login attempt; ``False`` = refuse it unread."""
    with _lock:
        ips = _known.get(key)
        seen = ips.get(ip) if ips else None
        if seen is not None and monotonic() - seen < _KNOWN_TTL_SECONDS:
            return True
    return _attempts.allow(key)


def remember_success(key: str, ip: str) -> None:
    """The owner proved who they are from ``ip`` (sign-in or reset)."""
    with _lock:
        ips = _known.setdefault(key, OrderedDict())
        ips.pop(ip, None)
        ips[ip] = monotonic()
        while len(ips) > _KNOWN_MAX_IPS:
            ips.popitem(last=False)
        _known.move_to_end(key)
        while len(_known) > _KNOWN_MAX_ACCOUNTS:
            _known.popitem(last=False)


def reset() -> None:
    """Drop all state (tests)."""
    _attempts.reset()
    with _lock:
        _known.clear()
