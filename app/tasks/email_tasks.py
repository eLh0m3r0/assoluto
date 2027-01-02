"""Background email tasks.

Every public function here takes an :class:`EmailSender` rather than
reading a global so that tests can plug in a :class:`CaptureSender`
without monkey-patching.

### Locale handling

Single-recipient emails (invitations, verification, password reset)
take a ``locale`` keyword. The caller is responsible for resolving it
via :func:`app.services.locale_service.resolve_email_locale` before
scheduling the task — the service layer owns the
recipient/customer/tenant lookup and keeps this task module free of
DB plumbing.

Order notifications arrive pre-addressed instead: one
``OrderNotification`` per recipient, each already carrying its own
locale (see :mod:`app.services.notification_service`). One payload is
one email, so a US contact and a Czech staff user on the same event
each get their own render, and a failed send affects only that
recipient.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from typing import Any

from app.demo.guard import DemoLookupFailed
from app.email.sender import EmailSender, render_email
from app.logging import get_logger
from app.models.enums import STATUS_LABELS as _STATUS_LABELS

log = get_logger("app.tasks.email")

# Retry a failed send this many times before giving up. Kept small so
# the background-task queue doesn't build up on a sustained outage —
# if SMTP is down for more than a few minutes, operator intervention
# is warranted. Backoff is exponential on the same-ish order as TCP's
# typical retransmit window.
_MAX_ATTEMPTS = 3
_BACKOFF_BASE_SECONDS = 2.0


# Re-exported for callers that already import it from here. The map
# itself now lives next to the enum in ``app.models.enums`` — it had
# drifted into three copies (here, the orders router, the PDF service).
# The template's ``_(status_label)`` translates at render time using the
# recipient's locale, so the CS text stays out of Python entirely.
STATUS_LABELS = _STATUS_LABELS


def _safe_error_summary(exc: Exception) -> str:
    """Sanitise an exception message for inclusion in structured logs.

    SMTP libraries can echo bits of the rendered email body or DSN
    headers in their error reprs — and our reset / invite mails carry
    URL-embedded one-shot tokens that must never leak into the log
    pipeline. Strips anything that looks like a URL, query parameter,
    JWT-shape token, raw hex secret, or generic long base64-ish blob,
    then truncates.
    """
    import re

    cleaned = str(exc)
    # 1. Full URLs (http(s)://… up to next whitespace).
    cleaned = re.sub(r"https?://\S+", "[url]", cleaned)
    # 2. JWT-shape three-segment tokens.
    cleaned = re.sub(
        r"[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}",
        "[jwt]",
        cleaned,
    )
    # 3. ``key=value`` blobs with ≥12-char value (handles existing
    #    query-string vector and Bearer-with-equals).
    cleaned = re.sub(r"=([A-Za-z0-9_\-]{12,})", "=[redacted]", cleaned)
    # 4. Bearer / token / authorization header form: ``Bearer <token>``,
    #    ``Authorization: <token>``, ``X-Token: <token>``. Match the
    #    keyword (any case) plus optional colon/space, then redact the
    #    token-like run that follows.
    cleaned = re.sub(
        r"(?i)\b(bearer|authorization|x[-_]?token|token)\b\s*[:= ]\s*([A-Za-z0-9_\-]{16,})",
        r"\1 [redacted]",
        cleaned,
    )
    # 5. Standalone long hex blobs (32+ hex chars).
    cleaned = re.sub(r"\b[A-Fa-f0-9]{32,}\b", "[hex]", cleaned)
    return cleaned[:160]


def _send_with_retries(
    sender: EmailSender,
    kind: str,
    to: str,
    subject: str,
    html: str,
    text: str,
    max_attempts: int,
    reply_to: str | None = None,
) -> tuple[Exception | None, int]:
    """Try ``sender.send`` up to ``max_attempts`` times with exponential
    backoff. Returns ``(last_error_or_None, attempts_used)``; never raises.

    Each attempt logs both start and outcome with a duration so the
    operator can tell "Brevo took 9.5 s" apart from "DNS resolution
    bounced in 30 ms" when chasing the next silent-drop incident.
    """
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        log.info("email.attempt", kind=kind, to=to, attempt=attempt)
        started = time.monotonic()
        try:
            sender.send(to=to, subject=subject, html=html, text=text, reply_to=reply_to)
            duration_ms = int((time.monotonic() - started) * 1000)
            log.info(
                "email.sent",
                kind=kind,
                to=to,
                attempts=attempt,
                duration_ms=duration_ms,
            )
            return None, attempt
        except Exception as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            last_exc = exc
            if attempt < max_attempts:
                # Backoff: 2s, 4s, 8s …
                time.sleep(_BACKOFF_BASE_SECONDS**attempt)
                log.warning(
                    "email.retry",
                    kind=kind,
                    to=to,
                    attempt=attempt,
                    duration_ms=duration_ms,
                    error_class=type(exc).__name__,
                    error=_safe_error_summary(exc),
                )
    return last_exc, max_attempts


def _killswitch_engaged(kind: str, to: str, subject: str) -> bool:
    """True (and logged) when ENABLE_OUTBOUND_EMAILS=false.

    Operator can stop all outbound mail by flipping the flag in
    /etc/assoluto/env the moment a sending-platform block lands. Read at
    call time, not import time.
    """
    from app.config import get_settings

    if get_settings().enable_outbound_emails:
        return False
    log.warning(
        "email.disabled_via_killswitch",
        kind=kind,
        to=to,
        subject=subject[:80],
    )
    return True


def _suppressed_for_public_demo(kind: str, to: str, tenant_id: Any = None) -> bool:
    """True (and logged at info) when the mail belongs to the public demo.

    The public demo tenant (``PUBLIC_DEMO_TENANT``, E3) never sends mail:
    its addresses are fictional and anyone on the internet can trigger
    its notifications. Matched by the request flag that
    ``app.demo.guard`` sets, or by ``tenant_id`` for mail built outside a
    request (periodic jobs). See :func:`app.demo.guard.mail_suppressed`.
    """
    from app.demo.guard import mail_suppressed

    if not mail_suppressed(tenant_id):
        return False
    log.info("email.suppressed_public_demo", kind=kind, to=to)
    return True


def _safe_send(
    sender: EmailSender,
    kind: str,
    to: str,
    subject: str,
    html: str,
    text: str,
    tenant_id: Any = None,
    reply_to: str | None = None,
) -> None:
    """Send one pre-rendered email, retrying briefly on transient failures.

    Fire-and-forget: the caller is a FastAPI BackgroundTask running
    after the request has been served, so exceptions must not escape.
    We retry up to :data:`_MAX_ATTEMPTS` times with exponential backoff.
    Permanent errors (auth failure, invalid recipient) fail on every
    attempt and end up in the ``email.failed`` log with ``attempts`` set.

    Templated mails go through the durable outbox instead (see
    :func:`_render_and_send`); this direct path remains as the fallback
    when the outbox table can't be written.
    """
    if _killswitch_engaged(kind, to, subject):
        return
    try:
        if _suppressed_for_public_demo(kind, to, tenant_id):
            return
    except DemoLookupFailed:
        log.error("email.dropped_demo_unknown", kind=kind, to=to)
        return

    last_exc, attempts = _send_with_retries(
        sender, kind, to, subject, html, text, _MAX_ATTEMPTS, reply_to=reply_to
    )
    if last_exc is None:
        return
    log.error(
        "email.failed",
        kind=kind,
        to=to,
        attempts=attempts,
        error_class=type(last_exc).__name__,
        error=_safe_error_summary(last_exc),
    )


def _render_and_send(
    sender: EmailSender,
    kind: str,
    template: str,
    to: str,
    context: dict,
    locale: str | None,
    tenant_id: Any = None,
    reply_to: str | None = None,
) -> None:
    """Persist ``template`` for ``to`` in the outbox and send it.

    With the outbox enabled (default) the mail is written to
    ``email_outbox`` first and attempted inline; if every quick retry
    fails, the ``deliver_email_outbox`` job keeps retrying with backoff
    (audit BE-09). If the outbox can't be written, or is disabled, this
    is the old direct render + send.

    ``reply_to`` is where the recipient's answer belongs. Mail without it
    is answered to ``SMTP_FROM``, i.e. to the platform operator.
    """
    from app.config import get_settings

    if _killswitch_engaged(kind, to, template):
        return
    try:
        if _suppressed_for_public_demo(kind, to, tenant_id):
            return
    except DemoLookupFailed:
        # The outbox asks again before it sends the row.
        pass
    if get_settings().email_outbox_enabled:
        from app.email.outbox import deliver_via_outbox

        if deliver_via_outbox(
            sender,
            kind=kind,
            template=template,
            to=to,
            context=context,
            locale=locale,
            max_tries=_MAX_ATTEMPTS,
            tenant_id=tenant_id,
            reply_to=reply_to,
        ):
            return
    rendered = render_email(template, context, locale=locale)
    _safe_send(
        sender, kind, to, rendered.subject, rendered.html, rendered.text, tenant_id, reply_to
    )


def send_invitation(
    sender: EmailSender,
    *,
    to: str,
    tenant_name: str,
    customer_name: str,
    contact_name: str,
    invite_url: str,
    locale: str | None = None,
    powered_by_url: str = "",
    reply_to: str | None = None,
) -> None:
    """Send an invitation email to a new customer contact.

    ``powered_by_url`` renders the "Powered by Assoluto" footer line
    (MKT-9); empty hides it.
    """
    _render_and_send(
        sender,
        "invitation",
        "invitation",
        to,
        {
            "tenant_name": tenant_name,
            "customer_name": customer_name,
            "contact_name": contact_name,
            "invite_url": invite_url,
            "powered_by_url": powered_by_url,
        },
        locale,
        reply_to=reply_to,
    )


def send_contact_message(
    sender: EmailSender,
    *,
    to: str,
    name: str,
    email: str,
    message: str,
    locale: str | None = None,
) -> None:
    """Forward a public contact-form message to the operator.

    Through the outbox like every other mail (it used to exist only in
    memory, so an SMTP outage lost the lead), and answerable with a plain
    "Reply" (F-BIZ-013).
    """
    _render_and_send(
        sender,
        "contact",
        "contact_message",
        to,
        {"name": name, "email": email, "message": message},
        locale,
        reply_to=email,
    )


def send_email_verification(
    sender: EmailSender,
    *,
    to: str,
    full_name: str,
    company_name: str,
    verify_url: str,
    locale: str | None = None,
) -> None:
    """Send the platform signup email-verification link."""
    _render_and_send(
        sender,
        "email_verification",
        "email_verification",
        to,
        {
            "full_name": full_name,
            "company_name": company_name,
            "verify_url": verify_url,
        },
        locale,
    )


def send_signup_link(
    sender: EmailSender, *, to: str, complete_url: str, locale: str | None = None
) -> None:
    """Mail the link that finishes a signup.

    The address may be a stranger's that a bot typed in, so the mail repeats
    nothing else from the form: it must not carry someone's message.
    """
    _render_and_send(
        sender, "signup_link", "signup_link", to, {"complete_url": complete_url}, locale
    )


def send_staff_invitation(
    sender: EmailSender,
    *,
    to: str,
    tenant_name: str,
    invitee_name: str,
    invite_url: str,
    locale: str | None = None,
) -> None:
    """Send an invitation email to a new tenant staff user."""
    _render_and_send(
        sender,
        "staff_invitation",
        "staff_invitation",
        to,
        {
            "tenant_name": tenant_name,
            "invitee_name": invitee_name,
            "invite_url": invite_url,
        },
        locale,
    )


def send_password_reset(
    sender: EmailSender,
    *,
    to: str,
    tenant_name: str,
    full_name: str,
    reset_url: str,
    locale: str | None = None,
) -> None:
    """Send a password-reset e-mail carrying a one-shot URL."""
    _render_and_send(
        sender,
        "password_reset",
        "password_reset",
        to,
        {
            "tenant_name": tenant_name,
            "full_name": full_name,
            "reset_url": reset_url,
        },
        locale,
    )


def send_order_notification(sender: EmailSender, notification: Any) -> None:
    """Render and send one order notification.

    Takes an :class:`~app.services.notification_service.OrderNotification`
    or :class:`~app.services.notification_service.OrderDigestNotification`
    — both expose ``template``, ``recipient`` and ``context()``, which is
    the whole contract. Adding a new event therefore needs no change
    here: define the enum member and drop in the template triple.

    The payload is built while the request's DB session is still open
    (see CLAUDE.md §2) so this function never touches the database.
    """
    _render_and_send(
        sender,
        notification.event.value,
        notification.template,
        notification.recipient.email,
        notification.context(),
        notification.recipient.locale,
        getattr(notification, "tenant_id", None),
        getattr(notification, "reply_to", None),
    )


def send_order_notifications(sender: EmailSender, notifications: Iterable[Any]) -> None:
    """Send a batch of payloads in one background task.

    One task per recipient would be correct but wasteful for a bulk
    transition; a single task keeps the ``BackgroundTasks`` list short.

    Each payload is isolated. ``_safe_send`` already swallows SMTP
    failures, but rendering happens *before* it — so a template or
    format error for one recipient would otherwise abort every recipient
    queued behind them in the same task.
    """
    for notification in notifications:
        try:
            send_order_notification(sender, notification)
        except Exception as exc:
            log.error(
                "email.render_failed",
                kind=getattr(notification, "template", "unknown"),
                error_class=type(exc).__name__,
                error=_safe_error_summary(exc),
            )


def send_trial_nurture(
    sender: EmailSender,
    *,
    to: str,
    stage: str,
    full_name: str,
    tenant_name: str,
    portal_url: str,
    billing_url: str = "",
    trial_end_date: str = "",
    days_left: int = 0,
    pending_contacts: list[dict] | None = None,
    early_access: bool = False,
    locale: str | None = None,
) -> None:
    """Send one trial-nurture or activation email.

    ``stage`` is one of ``day1`` / ``day7`` / ``ending14`` / ``ending``
    (the ``trial_<stage>`` triples) or ``invite`` / ``no_login`` (the
    behaviour-based ``activation_*`` triples) — see
    :data:`NURTURE_TEMPLATES`. ``early_access`` switches the ending
    mails to the "free early access ends on …" copy (E1). Scheduled by
    ``app.tasks.periodic.send_trial_nurture_emails``.
    """
    template = NURTURE_TEMPLATES.get(stage, f"trial_{stage}")
    _render_and_send(
        sender,
        template,
        template,
        to,
        {
            "full_name": full_name,
            "tenant_name": tenant_name,
            "portal_url": portal_url,
            "customers_url": f"{portal_url.rstrip('/')}/app/customers",
            "billing_url": billing_url,
            "trial_end_date": trial_end_date,
            "days_left": days_left,
            "pending_contacts": pending_contacts or [],
            "early_access": early_access,
        },
        locale,
    )


def send_contact_erased_notice(
    sender: EmailSender,
    *,
    to: str,
    tenant_name: str,
    customer_name: str,
    customer_url: str,
    remaining_contacts: int,
    locale: str | None = None,
) -> None:
    """Tell a tenant admin that a customer contact erased themselves
    (GDPR Art. 17 self-service; audit SEC-10). Carries no data about the
    erased person — only which customer lost a contact."""
    _render_and_send(
        sender,
        "contact_erased",
        "contact_erased",
        to,
        {
            "tenant_name": tenant_name,
            "customer_name": customer_name,
            "customer_url": customer_url,
            "remaining_contacts": remaining_contacts,
        },
        locale,
    )


def send_billing_notice(
    sender: EmailSender,
    *,
    to: str,
    stage: str,
    status: str,
    full_name: str,
    tenant_name: str,
    billing_url: str,
    access_end_date: str,
    continue_requested: bool = False,
    locale: str | None = None,
    tenant_id: Any = None,
) -> None:
    """Tell a tenant admin that access to the portal is about to end.

    ``stage`` is ``expired`` (trial over), ``past_due`` (invoice unpaid)
    or ``final`` (last warning). Every stage names ``access_end_date``.
    """
    _render_and_send(
        sender,
        f"billing_notice_{stage}",
        "billing_notice",
        to,
        {
            "stage": stage,
            "status": status,
            "full_name": full_name,
            "tenant_name": tenant_name,
            "billing_url": billing_url,
            "access_end_date": access_end_date,
            "continue_requested": continue_requested,
        },
        locale,
        tenant_id,
    )


def send_operator_billing_notice(
    sender: EmailSender,
    *,
    to: str,
    kind: str,
    tenant_name: str,
    tenant_slug: str,
    admin_url: str,
    date: str = "",
    plan_name: str = "",
    requested_by: str = "",
    locale: str | None = None,
) -> None:
    """Tell the operator to act on a manually invoiced subscription.

    ``kind`` is ``continue`` (the tenant wants an invoice) or
    ``paid_until`` (the paid period ends on ``date``).
    """
    _render_and_send(
        sender,
        f"operator_billing_{kind}",
        "operator_billing",
        to,
        {
            "kind": kind,
            "tenant_name": tenant_name,
            "tenant_slug": tenant_slug,
            "admin_url": admin_url,
            "date": date,
            "plan_name": plan_name,
            "requested_by": requested_by,
        },
        locale,
    )


#: Nurture stage → email template basename. Time-based trial stages keep
#: their historical ``trial_<stage>`` names; the behaviour-based
#: activation nudges (BIZ-16) have their own triples.
NURTURE_TEMPLATES: dict[str, str] = {
    "day1": "trial_day1",
    "day7": "trial_day7",
    "ending14": "trial_ending14",
    "ending": "trial_ending",
    "invite": "activation_invite_customer",
    "no_login": "activation_contact_no_login",
}
