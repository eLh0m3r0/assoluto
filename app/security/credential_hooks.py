"""Hook: "a tenant user has a new password" (F-SEC-003).

On the hosted platform the same person also has a platform account with
its own password hash. Core may not import ``app.platform`` (CLAUDE.md
§6), so the platform package registers a listener here at install time.
Self-hosted installs register nothing and the call is a no-op.

A listener that raises fails the whole password change on purpose: the
user must never be told "password changed" while the old one still opens
their portal through the platform login.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class UserPasswordChanged:
    tenant_id: UUID
    user_id: UUID
    email: str
    new_password_hash: str
    #: The password being replaced, when the user typed it (self-service
    #: change). ``None`` for a reset through an e-mailed link.
    current_password: str | None = None


Listener = Callable[[UserPasswordChanged], Awaitable[None]]

_listener: Listener | None = None


def set_user_password_listener(listener: Listener | None) -> None:
    global _listener
    _listener = listener


async def user_password_changed(event: UserPasswordChanged) -> None:
    if _listener is not None:
        await _listener(event)
