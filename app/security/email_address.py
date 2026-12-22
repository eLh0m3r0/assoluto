"""One strict rule for every address the app is going to send mail to.

``a@x.cz, b@y.cz`` used to be accepted as one contact, and SMTP then
delivered the invitation to both (audit 2026-12-22, F-SEC-005).
"""

from __future__ import annotations


class InvalidEmailAddress(ValueError):
    """Not exactly one syntactically valid address."""


def normalize_email(raw: str | None) -> str:
    """Return the lower-cased address, or raise :class:`InvalidEmailAddress`.

    Accepts exactly one bare address: no lists, no display names, no line
    breaks. Deliverability is not checked. Internal domains such as
    ``firma.local`` are allowed, self-hosted portals use them.
    """
    # Imported lazily: it pulls in dnspython.
    from email_validator import EmailNotValidError, validate_email

    candidate = (raw or "").strip()
    # The library refuses the reserved ``.local`` outright. Check everything
    # else about such an address by standing in an ordinary domain.
    internal = candidate.lower().endswith(".local")
    if internal:
        candidate = candidate[: -len(".local")] + ".example.com"
    try:
        # No SMTPUTF8: our mail is sent without it, so an accented local
        # part could be stored but never delivered.
        info = validate_email(candidate, check_deliverability=False, allow_smtputf8=False)
    except EmailNotValidError as exc:
        raise InvalidEmailAddress(str(exc)) from exc
    address = (info.ascii_email or info.normalized).lower()
    return address.removesuffix(".example.com") + ".local" if internal else address


def safe_reply_to(raw: str | None) -> str | None:
    """A usable ``Reply-To`` value, or ``None``.

    Never raises: a mail without the header beats a mail that is lost.
    """
    if not raw:
        return None
    try:
        return normalize_email(raw)
    except InvalidEmailAddress:
        return None
