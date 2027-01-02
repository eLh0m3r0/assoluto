"""Per-recipient-email rate limits.

Complements the per-IP throttle in :mod:`app.security.rate_limit`.

Per-IP is effective against a single-source attacker hammering one
endpoint, but it leaves a blind spot: an attacker who rotates source
IPs (cheap VPN exit pools, botnets) can still bombard a single
victim's inbox with password-reset links, re-sent invitations, or
verification emails. Those aren't account-takeover on their own, but
spamming someone's inbox with ten legitimate-looking "reset your
password" mails is a phishing primer.

This module tracks attempts per lower-cased recipient email in a
sliding-window buckets, entirely in-process. A multi-worker deploy
can drop the limit per-worker (which is actually the *upper* bound
across the fleet), but if you need tight shared state switch to
Redis-backed storage.

Usage::

    from app.security.email_throttle import PASSWORD_RESET_THROTTLE
    if not PASSWORD_RESET_THROTTLE.allow(email):
        # silently drop — don't leak that the address is throttled
        return _generic_success_page(request)
"""

from __future__ import annotations

from collections import deque
from threading import Lock
from time import monotonic


class EmailThrottle:
    """Sliding-window per-email limiter.

    ``max_attempts`` within ``window_seconds`` before ``allow()`` starts
    returning ``False``. Entries are kept in a ``deque`` per key; eviction
    happens on access (O(k) amortised). Process-local.
    """

    # Evict keys whose newest timestamp is older than this many windows
    # back. Bounded so a long-running process handling a stream of
    # unique addresses doesn't accumulate dead buckets forever.
    _EVICT_AFTER_WINDOWS = 4
    # Run the sweep every N allow() calls. Amortises the O(bucket_count)
    # sweep so individual requests don't get slow on big states.
    _EVICT_EVERY_N = 512

    def __init__(
        self, max_attempts: int, window_seconds: int, *, merge_aliases: bool = False
    ) -> None:
        if max_attempts <= 0 or window_seconds <= 0:
            raise ValueError("max_attempts and window_seconds must be positive")
        self._max = max_attempts
        self._win = float(window_seconds)
        # ``jan+1@firma.cz`` and ``jan+2@firma.cz`` land in one mailbox.
        self._merge_aliases = merge_aliases
        self._buckets: dict[str, deque[float]] = {}
        self._lock = Lock()
        self._hits_since_sweep = 0

    def allow(self, email: str) -> bool:
        """Record a new attempt and return whether it's within the cap."""
        key = (email or "").strip().lower()
        if self._merge_aliases and "@" in key:
            local, _, domain = key.rpartition("@")
            key = f"{local.split('+', 1)[0] or local}@{domain}"
        if not key:
            # No email = nothing to throttle on; fall back to per-IP.
            return True
        now = monotonic()
        cutoff = now - self._win
        with self._lock:
            self._hits_since_sweep += 1
            if self._hits_since_sweep >= self._EVICT_EVERY_N:
                self._evict_stale_locked(now)
                self._hits_since_sweep = 0

            q = self._buckets.get(key)
            if q is None:
                q = deque()
                self._buckets[key] = q
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self._max:
                return False
            q.append(now)
            return True

    def _evict_stale_locked(self, now: float) -> None:
        """Drop buckets whose newest entry is older than ``_EVICT_AFTER_WINDOWS``
        windows ago. Caller must hold ``self._lock``."""
        stale_cutoff = now - self._win * self._EVICT_AFTER_WINDOWS
        stale_keys = [k for k, q in self._buckets.items() if not q or q[-1] < stale_cutoff]
        for k in stale_keys:
            del self._buckets[k]

    def reset(self) -> None:
        """Drop all state. Used by tests."""
        with self._lock:
            self._buckets.clear()
            self._hits_since_sweep = 0


# Singleton throttles, tuned per endpoint. Thresholds are deliberately
# generous for humans ("I typoed the email three times") but tight
# enough that a mass-mail script is caught.

# 5 reset links per email per hour. Legitimate flow needs 1.
PASSWORD_RESET_THROTTLE = EmailThrottle(max_attempts=5, window_seconds=60 * 60)

# 3 invite resends per email per hour. Legitimate flow needs maybe 2.
INVITE_RESEND_THROTTLE = EmailThrottle(max_attempts=3, window_seconds=60 * 60)

# 5 signup links per mailbox per day, sent and resent together. Legitimate
# flow needs 1. Anybody can enter a stranger's address, hence the aliases.
SIGNUP_THROTTLE = EmailThrottle(max_attempts=5, window_seconds=60 * 60 * 24, merge_aliases=True)

# 5 verification resends per email per day.
VERIFY_RESEND_THROTTLE = EmailThrottle(max_attempts=5, window_seconds=60 * 60 * 24)

# Invitations per supplier per day, on top of the per-IP limits (audit
# 2026-12-22, F-SEC-005): anyone can sign up, so an unlimited invite form
# is a mail relay in Assoluto's name. Keyed by tenant id, resends count.
# A trial has not paid for anything yet and gets the tighter cap; it still
# covers inviting a whole customer base in one afternoon.
_DAY = 60 * 60 * 24
TENANT_INVITE_THROTTLE = EmailThrottle(max_attempts=200, window_seconds=_DAY)
TRIAL_INVITE_THROTTLE = EmailThrottle(max_attempts=50, window_seconds=_DAY)
_TRIAL_STATUSES = frozenset({"trialing", "demo"})


def tenant_may_invite(tenant_id: object, subscription_status: str | None) -> bool:
    """Record one invitation mail and say whether the tenant may send it.

    ``subscription_status`` is what ``app.deps`` put on ``request.state``;
    ``None`` (self-hosted, no subscription) gets the normal cap.
    """
    throttle = (
        TRIAL_INVITE_THROTTLE if subscription_status in _TRIAL_STATUSES else TENANT_INVITE_THROTTLE
    )
    return throttle.allow(str(tenant_id))
