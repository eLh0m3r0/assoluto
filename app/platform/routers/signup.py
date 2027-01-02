"""Self-signup, email verification, and onboarding routes.

Lives under the platform package because these flows only make sense
when the hosted SaaS layer is turned on (``FEATURE_PLATFORM=true``).
Core self-hosted builds never mount this router.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, quote, urlsplit
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.i18n import t as _t
from app.logging import get_logger
from app.platform.deps import get_current_identity, get_platform_db, require_identity
from app.platform.models import Identity
from app.platform.pending_signup import (
    LINK_MAX_AGE_SECONDS,
    SignupRequest,
    complete_signup,
    find_signup,
    request_signup,
)
from app.platform.service import (
    DuplicateIdentityEmail,
    DuplicateTenantSlug,
    PlatformError,
    mark_email_verified,
)
from app.platform.session import PlatformSession, write_platform_session
from app.platform.validation import (
    SignupValidationError,
    parse_account_setup,
    parse_signup_form,
    validate_slug,
)
from app.security import turnstile
from app.security.contact_filter import is_disposable_email
from app.security.csrf import verify_csrf
from app.security.email_throttle import SIGNUP_THROTTLE, VERIFY_RESEND_THROTTLE
from app.security.form_timing import check_stamp, issue_stamp
from app.security.headers import signup_csp
from app.security.rate_limit import _client_ip
from app.security.rate_limit import limit as rate_limit
from app.security.tokens import (
    ExpiredToken,
    InvalidToken,
    TokenPurpose,
    create_token,
    verify_token,
)
from app.tasks.email_tasks import send_email_verification, send_signup_link

router = APIRouter(tags=["platform-signup"], dependencies=[Depends(verify_csrf)])

# Verification tokens live for 24 h. Long enough to survive an overnight
# mail-delay, short enough to limit harm if a mailbox is compromised.
VERIFY_TOKEN_MAX_AGE_SECONDS = 24 * 3600


def _templates(request: Request):
    return request.app.state.templates


def _cookie_domain(settings: Settings) -> str | None:
    return settings.platform_cookie_domain or None


# ---------------------------------------------------------------- signup


@router.get("/platform/signup", response_class=HTMLResponse)
async def signup_form(
    request: Request,
    identity: Identity | None = Depends(get_current_identity),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Show the registration form (or bounce to tenant picker if logged in)."""
    if identity is not None:
        return RedirectResponse(
            url="/platform/select-tenant", status_code=status.HTTP_303_SEE_OTHER
        )
    ref, ref_tenant = _signup_ref_from_request(request)
    return _signup_page(
        request,
        settings,
        form={
            "ref": ref,
            "ref_t": ref_tenant,
            "form_stamp": issue_stamp(settings.app_secret_key),
        },
        errors={},
    )


# Attribution for the "Powered by Assoluto" footer (MKT-9). The footer
# links to ``<apex>/?ref=portal&t=<tenant slug>``; the visitor then
# clicks through to this page. No cookie is set: the pair is read from
# this page's own query string, or from the same-origin ``Referer`` (the
# browser default ``strict-origin-when-cross-origin`` policy keeps the
# full URL for same-origin navigations), and carried in hidden fields.
_ALLOWED_REFS = frozenset({"portal"})
_REF_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")


def _clean_ref(ref: str, ref_tenant: str) -> tuple[str, str]:
    ref = (ref or "").strip().lower()
    ref_tenant = (ref_tenant or "").strip().lower()
    if ref not in _ALLOWED_REFS:
        return "", ""
    if not _REF_SLUG_RE.fullmatch(ref_tenant):
        ref_tenant = ""
    return ref, ref_tenant


def _signup_ref_from_request(request: Request) -> tuple[str, str]:
    params = request.query_params
    if params.get("ref"):
        return _clean_ref(params.get("ref", ""), params.get("t", ""))
    referer = request.headers.get("referer") or ""
    if not referer:
        return "", ""
    parsed = urlsplit(referer)
    # Same-origin only — a foreign site must not be able to plant a ref.
    if parsed.netloc and parsed.netloc != request.url.netloc:
        return "", ""
    query = parse_qs(parsed.query)
    return _clean_ref((query.get("ref") or [""])[0], (query.get("t") or [""])[0])


def _safe_plan_code(plan: str) -> str:
    """Allow only the public plan codes through to the verify-sent redirect."""
    allowed = {"starter", "pro"}
    return plan if plan in allowed else ""


def _signup_page(
    request: Request, settings: Settings, *, form: dict, errors: dict, status_code: int = 200
) -> HTMLResponse:
    html = _templates(request).render(
        request,
        "platform/signup.html",
        {
            "errors": errors,
            "form": form,
            "turnstile_site_key": settings.turnstile_site_key if settings.turnstile_enabled else "",
            "principal": None,
        },
    )
    response = HTMLResponse(html, status_code=status_code)
    if settings.turnstile_enabled:
        response.headers["content-security-policy"] = signup_csp(settings.platform_cookie_domain)
    return response


@router.post("/platform/signup", response_class=HTMLResponse)
@rate_limit("10/15 minutes")
async def signup_submit(
    request: Request,
    background_tasks: BackgroundTasks,
    company_name: str = Form(...),
    slug: str = Form(""),
    owner_email: str = Form(...),
    plan: str = Form(""),
    website: str = Form(""),
    ref: str = Form(""),
    ref_t: str = Form(""),
    form_stamp: str = Form(""),
    turnstile_token: str = Form("", alias=turnstile.FORM_FIELD),
    db: AsyncSession = Depends(get_platform_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Step one: remember the request and mail a link. Creates no portal.

    The sieves below only save strangers from our mail. What keeps fake
    portals out is that :func:`signup_complete_submit` needs the mailbox.
    """
    log = get_logger("app.platform.signup")

    # Honeypot — a field people never see. Pretend it worked, so the bot
    # doesn't iterate (audit BE-07).
    if website.strip():
        log.info("signup.honeypot_tripped", length=len(website))
        html = _templates(request).render(
            request,
            "platform/signup_sent.html",
            {"email": owner_email or "", "sent_token": "", "principal": None},
        )
        return HTMLResponse(html)

    clean_ref, clean_ref_t = _clean_ref(ref, ref_t)
    form_raw = {
        "company_name": company_name,
        "slug": slug,
        "owner_email": owner_email,
        # Keep the plan picked on /pricing across a validation error —
        # without it the re-rendered form lost ``?plan=pro`` and the
        # corrected submit silently started a Starter trial (UX-27).
        "plan": _safe_plan_code(plan),
        "ref": clean_ref,
        "ref_t": clean_ref_t,
        # Carried over, so a corrected form is not "too fast" again.
        "form_stamp": form_stamp,
    }

    def refuse(field: str, message: str, status_code: int = 400) -> HTMLResponse:
        return _signup_page(
            request, settings, form=form_raw, errors={field: message}, status_code=status_code
        )

    not_verified = _t(
        request,
        "We could not verify that a person sent the form, so nothing has been sent yet. "
        "Please send it once more. If it keeps happening, write to us at {email}.",
    ).format(email=settings.platform_operator_email)

    # Sent faster than a person can fill it in. Said openly and everything
    # stays filled in, so a visitor the check gets wrong just sends it again.
    timing = check_stamp(settings.app_secret_key, form_stamp, settings.signup_min_fill_seconds)
    if timing.verdict != "ok":
        log.info("signup.bot_guard_refused", reason=timing.verdict, seconds=timing.seconds)
        if timing.verdict != "too_fast":
            form_raw["form_stamp"] = issue_stamp(settings.app_secret_key)
        return refuse("form", not_verified)

    # Throwaway-inbox domains: the same list the contact form drops
    # silently. Here a real person may be behind it, so say why (BIZ-09).
    # The random-local-part heuristic the contact form also uses is NOT
    # applied: it matches real addresses like ``novakjosef1985@…``.
    if is_disposable_email(owner_email):
        log.info("signup.disposable_email_rejected", domain=(owner_email or "").rsplit("@", 1)[-1])
        return refuse(
            "owner_email",
            _t(
                request,
                "Please use a permanent work email address — we send order notifications there.",
            ),
        )

    try:
        form = parse_signup_form(
            company_name=company_name,
            slug=slug,
            owner_email=owner_email,
        )
    except SignupValidationError as exc:
        return refuse(exc.field, exc.localized(lambda m: _t(request, m)))

    if settings.turnstile_enabled and not turnstile_token:
        # A blocker or a company firewall: "send it again" would not help.
        log.info("signup.bot_guard_refused", reason="turnstile_missing", seconds=timing.seconds)
        return refuse(
            "form",
            _t(
                request,
                "The check against bots did not load or has not finished. Wait a moment, or "
                "allow challenges.cloudflare.com in your browser. Or write to us at {email}.",
            ).format(email=settings.platform_operator_email),
        )
    if settings.turnstile_enabled and not await turnstile.verify(
        settings.turnstile_secret_key, turnstile_token
    ):
        log.info("signup.bot_guard_refused", reason="turnstile", seconds=timing.seconds)
        return refuse("form", not_verified)

    try:
        pending = await request_signup(
            db,
            form,
            plan=_safe_plan_code(plan),
            ref=clean_ref,
            ref_tenant=clean_ref_t,
        )
    except DuplicateTenantSlug:
        return refuse("slug", _t(request, "This subdomain is already taken."))
    except DuplicateIdentityEmail:
        return refuse(
            "owner_email", _t(request, "An account with this email already exists. Please sign in.")
        )

    # The per-IP limit above never sees someone who rotates addresses and
    # keeps mailing one victim.
    if not SIGNUP_THROTTLE.allow(form.owner_email):
        await db.rollback()
        return refuse(
            "owner_email",
            _t(
                request,
                "We have already sent links to this address today. "
                "Check your inbox and spam folder, or try again tomorrow.",
            ),
            status_code=429,
        )

    # Commit BEFORE scheduling the email task (CLAUDE.md §2).
    await db.commit()
    # Shows whether SIGNUP_MIN_FILL_SECONDS sits well between bots and people.
    log.info("signup.requested", seconds=timing.seconds)
    _mail_signup_link(request, background_tasks, settings, pending)
    return RedirectResponse(
        url=_sent_url(settings, pending.id), status_code=status.HTTP_303_SEE_OTHER
    )


def _sent_url(settings: Settings, signup_id: UUID) -> str:
    token = create_token(
        settings.app_secret_key, TokenPurpose.SIGNUP_SENT, {"signup_id": str(signup_id)}
    )
    return f"/platform/signup/sent?token={token}"


def _build_complete_url(settings: Settings, signup_id: UUID) -> str:
    token = create_token(
        settings.app_secret_key, TokenPurpose.SIGNUP_COMPLETE, {"signup_id": str(signup_id)}
    )
    return f"{settings.app_base_url.rstrip('/')}/platform/signup/complete?token={token}"


def _mail_signup_link(
    request: Request,
    background_tasks: BackgroundTasks,
    settings: Settings,
    pending: SignupRequest,
) -> None:
    background_tasks.add_task(
        send_signup_link,
        request.app.state.email_sender,
        to=pending.email,
        complete_url=_build_complete_url(settings, pending.id),
        locale=getattr(request.state, "locale", settings.default_locale),
    )


async def _signup_from_token(
    db: AsyncSession, settings: Settings, purpose: str, token: str, *, lock: bool = False
) -> SignupRequest | None:
    """The pending signup behind a link, or None: expired, used up, forged."""
    try:
        payload = verify_token(settings.app_secret_key, purpose, token, LINK_MAX_AGE_SECONDS)
        signup_id = UUID(str(payload["signup_id"]))
    except (ExpiredToken, InvalidToken, KeyError, ValueError):
        return None
    return await find_signup(db, signup_id, lock=lock)


@router.get("/platform/signup/sent", response_class=HTMLResponse)
async def signup_sent(
    request: Request,
    token: str = "",
    db: AsyncSession = Depends(get_platform_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    """ "Check your inbox", with a button to send the link again."""
    pending = await _signup_from_token(db, settings, TokenPurpose.SIGNUP_SENT, token)
    if pending is None:
        return RedirectResponse(url="/platform/signup", status_code=status.HTTP_303_SEE_OTHER)
    html = _templates(request).render(
        request,
        "platform/signup_sent.html",
        {
            "email": pending.email,
            "sent_token": token,
            "plan": pending.plan,
            "principal": None,
            "notice": request.query_params.get("notice"),
            "error": request.query_params.get("error"),
        },
    )
    return HTMLResponse(html)


@router.post("/platform/signup/resend", response_class=HTMLResponse)
@rate_limit("3/5 minutes")
async def signup_resend(
    request: Request,
    background_tasks: BackgroundTasks,
    token: str = Form(""),
    db: AsyncSession = Depends(get_platform_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    pending = await _signup_from_token(db, settings, TokenPurpose.SIGNUP_SENT, token)
    if pending is None:
        return RedirectResponse(url="/platform/signup", status_code=status.HTTP_303_SEE_OTHER)
    if SIGNUP_THROTTLE.allow(pending.email):
        # Release the DB connection before the SMTP work (CLAUDE.md §2).
        await db.commit()
        _mail_signup_link(request, background_tasks, settings, pending)
        flash = ("notice", _t(request, "We have sent the link again."))
    else:
        flash = ("error", _t(request, "Too many e-mails for today. Please try again tomorrow."))
    return RedirectResponse(
        url=f"{_sent_url(settings, pending.id)}&{flash[0]}={quote(flash[1])}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


def _complete_page(
    request: Request,
    settings: Settings,
    pending: SignupRequest | None,
    *,
    token: str = "",
    form: dict | None = None,
    errors: dict | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """``pending=None`` renders "the link no longer works"."""
    html = _templates(request).render(
        request,
        "platform/signup_complete.html",
        {
            "pending": pending,
            "token": token,
            "form": form or {},
            "errors": errors or {},
            "portal_domain": (settings.platform_cookie_domain or "assoluto.eu").lstrip("."),
            "principal": None,
        },
    )
    return HTMLResponse(html, status_code=status_code)


@router.get("/platform/signup/complete", response_class=HTMLResponse)
async def signup_complete_form(
    request: Request,
    token: str = "",
    db: AsyncSession = Depends(get_platform_db),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    """Step two, from the mail. Opening the link changes nothing: mail
    scanners open links too."""
    pending = await _signup_from_token(db, settings, TokenPurpose.SIGNUP_COMPLETE, token)
    return _complete_page(
        request, settings, pending, token=token, status_code=200 if pending else 400
    )


@router.post("/platform/signup/complete", response_class=HTMLResponse)
@rate_limit("10/15 minutes")
async def signup_complete_submit(
    request: Request,
    token: str = Form(""),
    full_name: str = Form(""),
    password: str = Form(""),
    slug: str = Form(""),
    terms_accepted: str = Form(""),
    db: AsyncSession = Depends(get_platform_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Create the portal and sign its owner in.

    The terms are accepted here and not on the form: anybody can send the
    form with somebody else's address, and that would not be their consent.
    """
    pending = await _signup_from_token(db, settings, TokenPurpose.SIGNUP_COMPLETE, token, lock=True)
    if pending is None:
        return _complete_page(request, settings, None, status_code=400)
    form = {"full_name": full_name, "slug": slug, "terms_accepted": bool(terms_accepted)}

    def refuse(field: str, message: str) -> HTMLResponse:
        return _complete_page(
            request,
            settings,
            pending,
            token=token,
            form=form,
            errors={field: message},
            status_code=400,
        )

    try:
        # Posted only after the chosen subdomain turned out to be taken.
        chosen_slug = validate_slug(slug.strip().lower()) if slug.strip() else pending.slug
        owner_name, owner_password = parse_account_setup(
            full_name=full_name,
            password=password,
            email=pending.email,
            company_name=pending.company_name,
            slug=chosen_slug,
            terms_accepted=bool(terms_accepted),
        )
    except SignupValidationError as exc:
        return refuse(exc.field, exc.localized(lambda m: _t(request, m)))

    try:
        tenant, identity = await complete_signup(
            db,
            pending,
            slug=chosen_slug,
            full_name=owner_name,
            password=owner_password,
            # The real client, through the same trusted-proxy plumbing as the
            # rate limiter: part of the consent record (GDPR Art. 7).
            consent_ip=_client_ip(request),
            consent_version=settings.legal_doc_version,
        )
    except DuplicateTenantSlug:
        await db.rollback()
        return refuse(
            "slug",
            _t(request, "This subdomain has been taken in the meantime. Please choose another."),
        )
    except DuplicateIdentityEmail:
        await db.rollback()
        return refuse(
            "form", _t(request, "An account with this email already exists. Please sign in.")
        )
    await db.commit()
    get_logger("app.platform.signup").info(
        "signup.completed", tenant=tenant.slug, ref=pending.ref, referring_tenant=pending.ref_tenant
    )

    # Log the new user straight in via the platform cookie — no need to
    # make them type the password again.
    response = RedirectResponse(url="/platform/signup/done", status_code=status.HTTP_303_SEE_OTHER)
    write_platform_session(
        response,
        settings.app_secret_key,
        PlatformSession(
            identity_id=str(identity.id),
            is_platform_admin=identity.is_platform_admin,
            session_version=identity.session_version,
        ),
        domain=_cookie_domain(settings),
        secure=settings.is_production,
    )
    return response


@router.get("/platform/signup/done", response_class=HTMLResponse)
async def signup_done(
    request: Request,
    identity: Identity = Depends(require_identity),
    db: AsyncSession = Depends(get_platform_db),
) -> HTMLResponse:
    selected_plan, tenant_slug = await _lookup_signup_selected_plan(db, identity.id)
    html = _templates(request).render(
        request,
        "platform/verify_email.html",
        {
            "success": True,
            "heading": _t(request, "Your portal is ready"),
            "message": _t(request, "The address is confirmed and the password is set."),
            "selected_plan": selected_plan,
            "tenant_slug": tenant_slug,
            "principal": None,
        },
    )
    return HTMLResponse(html)


# ------------------------------------------------- accounts from before 2027
# Until January 2027 the form created the account at once, unverified. The
# routes below let those people confirm it. New signups never get here.


def _build_verify_url(settings: Settings, identity_id: UUID) -> str:
    token = create_token(
        settings.app_secret_key,
        TokenPurpose.EMAIL_VERIFY,
        {"identity_id": str(identity_id)},
    )
    base = settings.app_base_url.rstrip("/")
    return f"{base}/platform/verify-email?token={token}"


# ------------------------------------------------------- "check your inbox"


@router.get("/platform/verify-sent", response_class=HTMLResponse)
async def verify_sent(
    request: Request,
    identity: Identity = Depends(require_identity),
) -> HTMLResponse:
    html = _templates(request).render(
        request,
        "platform/verify_sent.html",
        {"identity": identity, "principal": None},
    )
    return HTMLResponse(html)


# --------------------------------------------------------- verify email


@router.get("/platform/verify-email", response_class=HTMLResponse)
async def verify_email(
    request: Request,
    token: str,
    db: AsyncSession = Depends(get_platform_db),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    try:
        payload = verify_token(
            settings.app_secret_key,
            TokenPurpose.EMAIL_VERIFY,
            token,
            max_age_seconds=VERIFY_TOKEN_MAX_AGE_SECONDS,
        )
    except ExpiredToken:
        html = _templates(request).render(
            request,
            "platform/verify_email.html",
            {
                "success": False,
                "message": _t(
                    request, "The verification link has expired. You can request a new one."
                ),
                "principal": None,
            },
        )
        return HTMLResponse(html, status_code=400)
    except InvalidToken:
        html = _templates(request).render(
            request,
            "platform/verify_email.html",
            {
                "success": False,
                "message": _t(request, "The verification link is invalid."),
                "principal": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    try:
        identity_uuid = UUID(str(payload["identity_id"]))
    except (KeyError, ValueError):
        html = _templates(request).render(
            request,
            "platform/verify_email.html",
            {
                "success": False,
                "message": _t(request, "The verification link is malformed."),
                "principal": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    try:
        await mark_email_verified(db, identity_id=identity_uuid)
    except PlatformError:
        html = _templates(request).render(
            request,
            "platform/verify_email.html",
            {
                "success": False,
                "message": _t(request, "The account to verify was not found."),
                "principal": None,
            },
        )
        return HTMLResponse(html, status_code=404)

    await db.commit()

    # Look up any plan the user pre-selected on /pricing?plan=pro so
    # the success page can point them straight into checkout instead
    # of a generic "continue to the portal" dead-end.
    selected_plan, tenant_slug = await _lookup_signup_selected_plan(db, identity_uuid)

    html = _templates(request).render(
        request,
        "platform/verify_email.html",
        {
            "success": True,
            "message": _t(request, "Your email address has been verified."),
            "selected_plan": selected_plan,
            "tenant_slug": tenant_slug,
            "principal": None,
        },
    )
    return HTMLResponse(html)


async def _lookup_signup_selected_plan(
    db: AsyncSession, identity_id: UUID
) -> tuple[str | None, str | None]:
    """Return the ``selected_plan`` the user picked on /pricing (or None).

    Resolves the identity's first staff membership → that tenant →
    ``tenant.settings.get("selected_plan")``. Used only to power the
    post-verification "finish checkout" CTA; treats any error as
    "no plan selected" so a missing row never blocks verification.
    """
    from app.models.tenant import Tenant
    from app.platform.service import list_memberships_for_identity

    try:
        memberships = await list_memberships_for_identity(db, identity_id=identity_id)
    except Exception:
        return None, None

    for m in memberships:
        if m.user_id is None:
            continue
        tenant = (
            await db.execute(select(Tenant).where(Tenant.id == m.tenant_id))
        ).scalar_one_or_none()
        if tenant is None:
            continue
        chosen = (tenant.settings or {}).get("selected_plan")
        if chosen in {"starter", "pro"}:
            return chosen, tenant.slug
        return None, tenant.slug
    return None, None


# --------- public "check your email" page (for users not yet logged in) ---------


@router.get("/platform/check-email", response_class=HTMLResponse)
async def check_email_form(
    request: Request,
    email: str = "",
) -> HTMLResponse:
    """Public page shown when a user tries to log in but their Identity
    is still unverified. Pre-fills the resend form with the email they
    typed at login (passed via query param) so they don't have to type
    it again.
    """
    html = _templates(request).render(
        request,
        "platform/check_email.html",
        {"email": email, "principal": None, "sent": False},
    )
    return HTMLResponse(html)


@router.post("/platform/check-email", response_class=HTMLResponse)
@rate_limit("5/15 minutes")
async def check_email_resend(
    request: Request,
    background_tasks: BackgroundTasks,
    email: str = Form(...),
    db: AsyncSession = Depends(get_platform_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Public resend endpoint — accepts an email, looks up the Identity,
    sends a fresh verify link only if unverified. Always returns the
    "we sent it" page regardless of whether anything actually happened
    so we don't leak which emails own accounts (email enumeration
    defence). Rate-limited per IP.
    """
    email_norm = (email or "").strip().lower()

    sent = False
    if email_norm and VERIFY_RESEND_THROTTLE.allow(email_norm):
        identity = (
            await db.execute(select(Identity).where(Identity.email == email_norm))
        ).scalar_one_or_none()
        if identity is not None and identity.email_verified_at is None:
            company_name = await _company_name_for_identity(db, identity.id)
            verify_url = _build_verify_url(settings, identity.id)
            locale = getattr(request.state, "locale", settings.default_locale)
            # Release the DB connection before the SMTP work: FastAPI runs
            # background tasks BEFORE dependency cleanup, so without this the
            # session would sit "idle in transaction" for the whole send
            # (audit BE-08; CLAUDE.md §2).
            await db.commit()
            background_tasks.add_task(
                send_email_verification,
                request.app.state.email_sender,
                to=identity.email,
                full_name=identity.full_name,
                company_name=company_name,
                verify_url=verify_url,
                locale=locale,
            )
            sent = True

    html = _templates(request).render(
        request,
        "platform/check_email.html",
        {"email": email_norm, "principal": None, "sent": True, "_actually_sent": sent},
    )
    return HTMLResponse(html)


# ----------------------------------------------------------- resend link


@router.post("/platform/verify-resend", response_class=HTMLResponse)
@rate_limit("3/5 minutes")
async def resend_verification(
    request: Request,
    background_tasks: BackgroundTasks,
    identity: Identity = Depends(require_identity),
    db: AsyncSession = Depends(get_platform_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    if identity.email_verified_at is not None:
        return RedirectResponse(
            url="/platform/select-tenant", status_code=status.HTTP_303_SEE_OTHER
        )
    if not VERIFY_RESEND_THROTTLE.allow(identity.email):
        # Silently redirect — the endpoint's UX contract is "show
        # verify-sent page again", no need to leak the throttle state.
        return RedirectResponse(url="/platform/verify-sent", status_code=status.HTTP_303_SEE_OTHER)
    # Look up the identity's first staff-owned tenant so the resent
    # email renders the company name (round-3 Backend P2 — previously
    # ``company_name=""`` produced "Vítejte ve firmě " with a trailing
    # blank).
    company_name = await _company_name_for_identity(db, identity.id)
    verify_url = _build_verify_url(settings, identity.id)
    locale = getattr(request.state, "locale", settings.default_locale)
    # Release the DB connection before the SMTP work: FastAPI runs
    # background tasks BEFORE dependency cleanup, so without this the
    # session would sit "idle in transaction" for the whole send
    # (audit BE-08; CLAUDE.md §2).
    await db.commit()
    background_tasks.add_task(
        send_email_verification,
        request.app.state.email_sender,
        to=identity.email,
        full_name=identity.full_name,
        company_name=company_name,
        verify_url=verify_url,
        locale=locale,
    )
    return RedirectResponse(url="/platform/verify-sent", status_code=status.HTTP_303_SEE_OTHER)


async def _company_name_for_identity(db: AsyncSession, identity_id: UUID) -> str:
    """Best-effort lookup of a display-worthy tenant name for the resend email.

    Returns an empty string (the only safe fallback) on any failure —
    we never block a resend just because we can't render the greeting
    prettily.
    """
    from app.models.tenant import Tenant
    from app.platform.service import list_memberships_for_identity

    try:
        memberships = await list_memberships_for_identity(db, identity_id=identity_id)
    except Exception:
        return ""
    for m in memberships:
        if m.user_id is None:
            continue
        tenant = (
            await db.execute(select(Tenant).where(Tenant.id == m.tenant_id))
        ).scalar_one_or_none()
        if tenant is not None:
            return tenant.name
    return ""
