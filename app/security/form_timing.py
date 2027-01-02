"""How long a public form was open before it was sent.

The bots that register fake portals download the signup page and post it
back filled in about a second later, each time from another address, so
the per-IP limit never sees them. A person needs longer than that to type
a company name, an e-mail and a password.

The page carries a signed stamp of when it was rendered. Nothing is stored,
nothing is sent to a third party and JavaScript is not needed. A bot that
waits gets through: this raises the price, it is not proof of a human.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import time
from typing import Literal

from app.security.tokens import (
    ExpiredToken,
    InvalidToken,
    TokenPurpose,
    create_token,
    verify_token,
)

# A tab left open overnight still works; a harvested stamp does not work forever.
MAX_AGE_SECONDS = 24 * 3600

Verdict = Literal["ok", "too_fast", "expired", "missing"]


@dataclass(frozen=True)
class FormTiming:
    verdict: Verdict
    #: Seconds between rendering and sending; ``None`` without a valid stamp.
    seconds: float | None = None


def issue_stamp(secret_key: str) -> str:
    return create_token(secret_key, TokenPurpose.SIGNUP_FORM, {"at": time()})


def check_stamp(secret_key: str, stamp: str, min_seconds: int) -> FormTiming:
    """Judge a posted stamp. ``min_seconds=0`` switches the check off."""
    try:
        payload = verify_token(secret_key, TokenPurpose.SIGNUP_FORM, stamp, MAX_AGE_SECONDS)
        seconds = time() - float(payload["at"])
    except ExpiredToken:
        return FormTiming("ok" if min_seconds <= 0 else "expired")
    except (InvalidToken, KeyError, TypeError, ValueError):
        return FormTiming("ok" if min_seconds <= 0 else "missing")
    return FormTiming("too_fast" if seconds < min_seconds else "ok", round(seconds, 1))
