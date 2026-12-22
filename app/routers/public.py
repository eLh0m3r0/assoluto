"""Public routes: landing, login, logout, invite accept.

All of these render HTML templates. HTMX fragments are not used here —
auth pages are full page loads.
"""

from __future__ import annotations

from typing import cast

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.deps import (
    Principal,
    get_current_principal,
    get_current_tenant,
    get_db,
    resolve_signed_in,
)
from app.i18n import t as _t
from app.logging import get_logger
from app.models.tenant import Tenant
from app.security.csrf import verify_csrf
from app.security.rate_limit import limit as rate_limit
from app.security.session import (
    SessionData,
    clear_dead_session,
    clear_session,
    write_session,
)
from app.services import audit_service
from app.services.audit_service import ActorInfo, ActorType
from app.services.auth_service import (
    AccountDisabled,
    InvalidCredentials,
    InvalidInvitation,
    LoginResult,
    UnverifiedIdentity,
    accept_invitation,
    accept_staff_invite,
    authenticate,
    create_password_reset_token,
    decode_invitation_token,
    decode_password_reset_token,
    decode_staff_invite_token,
    find_principal_by_email,
    reset_password_with_token,
)

_auth_logger = get_logger("app.auth")

router = APIRouter(tags=["public"], dependencies=[Depends(verify_csrf)])

# Invitation links are valid for 7 days.
INVITE_MAX_AGE_SECONDS = 7 * 24 * 3600
# Password reset links are valid for 30 minutes.
PASSWORD_RESET_MAX_AGE_SECONDS = 30 * 60


def _templates(request: Request):
    return request.app.state.templates


def _safe_next_path(candidate: str) -> str:
    """Return ``candidate`` if it is a same-origin path, else ``"/"``.

    Defensive against open-redirect tricks:
    - must start with ``/``
    - must not start with ``//`` (protocol-relative URL)
    - must not contain a backslash (some browsers fold it to ``/``)
    - must not contain ``..`` segments (including URL-encoded ``%2e%2e``
      — round-3 defence-in-depth, Backend P2)
    - must not parse to a non-empty ``netloc`` once normalised
    - may carry a query string and fragment
    """
    from urllib.parse import unquote, urlsplit

    if not candidate or not candidate.startswith("/"):
        return "/"
    if candidate.startswith("//"):
        return "/"
    if "\\" in candidate:
        return "/"
    # Loop-decode to catch double/triple-encoded %2e%2e (%252e%252e).
    decoded = unquote(candidate)
    while unquote(decoded) != decoded:
        decoded = unquote(decoded)
    if ".." in decoded.split("?", 1)[0].split("/"):
        return "/"
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return "/"
    if parts.scheme or parts.netloc:
        return "/"
    return candidate


def _login_redirect(request: Request) -> RedirectResponse:
    return RedirectResponse(url="/app", status_code=status.HTTP_303_SEE_OTHER)


def _persist_session(
    request: Request,
    response: Response,
    settings: Settings,
    login: LoginResult,
) -> None:
    session_data = SessionData(
        principal_type=login.principal_type,  # type: ignore[arg-type]
        principal_id=str(login.principal_id),
        tenant_id=str(login.tenant_id),
        customer_id=str(login.customer_id) if login.customer_id else None,
        mfa_passed=False,
        session_version=login.session_version,
    )
    write_session(
        response,
        settings.app_secret_key,
        session_data,
        secure=settings.is_production,
    )


# ---------------------------------------------------------------- landing


@router.get("/", response_class=HTMLResponse)
async def landing(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Response:
    """Root landing.

    * If a tenant resolves AND the visitor is signed in → send them
      straight to the portal (``/app``) — seeing a marketing-style
      "Sign in" CTA when you're already signed in is confusing.
    * If a tenant resolves but no session → show the tenant landing
      with its primary "Sign in" CTA.
    * If no tenant resolves and ``FEATURE_PLATFORM`` is on → render
      the public marketing page on the apex.
    * Otherwise fall back to the tenant landing, which 404s as
      before.
    """
    from app.deps import resolve_tenant_slug

    slug = resolve_tenant_slug(request, settings)
    if slug is None and settings.feature_platform:
        from app.routers.www import marketing_context

        html = _templates(request).render(request, "www/index.html", marketing_context(settings))
        return HTMLResponse(html)

    from app.deps import get_current_tenant as _get_current_tenant

    tenant = await _get_current_tenant(request, settings)

    # Really signed in to THIS tenant — skip the landing page entirely.
    # A decodable cookie is not enough: /app would 401 on a dead one and
    # send the visitor straight back here (see ``resolve_signed_in``).
    if await resolve_signed_in(request, tenant, settings) is not None:
        return RedirectResponse(url="/app", status_code=status.HTTP_303_SEE_OTHER)

    response = HTMLResponse(_templates(request).render(request, "index.html", {"tenant": tenant}))
    clear_dead_session(request, response)
    return response


# ------------------------------------------------------------------ login


@router.get("/auth/login", response_class=HTMLResponse)
async def login_form(
    request: Request,
    tenant: Tenant = Depends(get_current_tenant),
    settings: Settings = Depends(get_settings),
    notice: str | None = None,
    next: str | None = None,
) -> Response:
    # Visitors who are really signed in to THIS tenant should not see the
    # login form. Any other cookie — foreign tenant, logged out elsewhere,
    # disabled account — must NOT be honoured here, or /app 401s and sends
    # them back: ERR_TOO_MANY_REDIRECTS with no way to sign in.
    if await resolve_signed_in(request, tenant, settings) is not None:
        dest = _safe_next_path(next) if next else "/app"
        if dest in ("/", "/auth/login"):
            dest = "/app"
        return RedirectResponse(url=dest, status_code=status.HTTP_303_SEE_OTHER)

    banner = None
    if notice == "password_reset":
        banner = _t(request, "Password changed. Sign in with your new password.")
    elif notice == "session_expired":
        banner = _t(request, "Your session expired. Sign in and submit the form again.")
    response = HTMLResponse(
        _templates(request).render(
            request,
            "auth/login.html",
            {"tenant": tenant, "error": None, "notice": banner, "next": next or ""},
        )
    )
    clear_dead_session(request, response)
    return response


@router.post("/auth/login", response_class=HTMLResponse)
@rate_limit("20/15 minutes")
async def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    next: str = Form(""),
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    from app.security import login_throttle
    from app.security.rate_limit import _client_ip as real_client_ip

    client_ip = real_client_ip(request)
    throttle_key = login_throttle.account_key(str(tenant.id), email)
    if not login_throttle.attempt_allowed(throttle_key, client_ip):
        _auth_logger.warning(
            "auth.login.account_throttled",
            email=email[:255],
            tenant=tenant.slug,
            ip=client_ip,
        )
        html = _templates(request).render(
            request,
            "auth/login.html",
            {
                "tenant": tenant,
                "email": email,
                "error": _t(
                    request,
                    "Too many sign-in attempts. Try again in 15 minutes, or reset your password.",
                ),
                "notice": None,
                "next": next,
            },
        )
        return HTMLResponse(
            html,
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(login_throttle.WINDOW_SECONDS)},
        )
    try:
        login = await authenticate(db, email, password)
    except AccountDisabled:
        # Account exists but is disabled — log to security stream so this
        # is investigable without polluting audit_events with anonymous
        # rows. Use the email the visitor typed so a brute-force pattern
        # is visible in logs.
        _auth_logger.warning(
            "auth.login.disabled",
            email=email[:255],
            tenant=tenant.slug,
            ip=client_ip,
        )
        html = _templates(request).render(
            request,
            "auth/login.html",
            {
                "tenant": tenant,
                "email": email,
                "error": _t(request, "Your account is disabled."),
                "notice": None,
                "next": next,
            },
        )
        return HTMLResponse(html, status_code=status.HTTP_403_FORBIDDEN)
    except InvalidCredentials:
        _auth_logger.warning(
            "auth.login.failed",
            email=email[:255],
            tenant=tenant.slug,
            ip=client_ip,
        )
        html = _templates(request).render(
            request,
            "auth/login.html",
            {
                "tenant": tenant,
                "email": email,
                "error": _t(request, "Invalid email or password."),
                "notice": None,
                "next": next,
            },
        )
        return HTMLResponse(html, status_code=status.HTTP_401_UNAUTHORIZED)
    except UnverifiedIdentity:
        # Self-signup users with an unverified Identity. Send them to
        # /platform/check-email which already explains the verify flow
        # and offers a resend button. Pre-fill the email so the resend
        # form doesn't ask for it again. Logged at info — this is a
        # legitimate UX state, not a security event.
        _auth_logger.info(
            "auth.login.unverified_identity",
            email=email[:255],
            tenant=tenant.slug,
            ip=client_ip,
        )
        from urllib.parse import quote as _qp

        return RedirectResponse(
            url=f"/platform/check-email?email={_qp(email)}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    login_throttle.remember_success(throttle_key, client_ip)

    # Successful login: write a real audit_events row and a security log.
    # The audit row makes "who logged in to this tenant when" queryable
    # by tenant admins; the log line surfaces the IP for incident response.
    await audit_service.record(
        db,
        action="auth.login",
        entity_type=login.principal_type,
        entity_id=login.principal_id,
        entity_label=login.email,
        actor=ActorInfo(
            type=cast(ActorType, login.principal_type),
            id=login.principal_id,
            label=login.email,
        ),
    )
    _auth_logger.info(
        "auth.login.success",
        email=login.email,
        tenant=tenant.slug,
        principal_type=login.principal_type,
        principal_id=str(login.principal_id),
        ip=client_ip,
    )

    dest = _safe_next_path(next) if next else "/app"
    response = RedirectResponse(url=dest, status_code=status.HTTP_303_SEE_OTHER)
    _persist_session(request, response, settings, login)
    return response


# ----------------------------------------------------------------- logout


@router.post("/auth/logout")
async def logout(
    request: Request,
    db: AsyncSession = Depends(get_db),
    principal: Principal | None = Depends(get_current_principal),
) -> Response:
    """Log out, and actually invalidate the session server-side.

    Deleting the cookie only removes the browser's copy. A token already
    captured — shared machine, synced browser profile, screenshot, proxy
    log — stayed valid for the remaining 14 days because nothing checked
    anything but the signature. Bumping ``session_version`` makes every
    outstanding cookie for this principal fail its next request, which
    is what a user pressing "log out" believes is happening.
    """
    response = RedirectResponse(url="/auth/login", status_code=status.HTTP_303_SEE_OTHER)
    if principal is not None:
        row = principal.raw
        row.session_version = (row.session_version or 0) + 1
        await db.commit()
    clear_session(response)
    return response


# ------------------------------------------------------- language switcher


@router.api_route("/set-lang", methods=["GET", "HEAD"])
async def set_language(
    request: Request,
    lang: str,
    next: str = "/",
    settings: Settings = Depends(get_settings),
) -> Response:
    """Persist the user's preferred UI locale in a cookie and redirect back.

    The ``next`` query parameter must be a same-origin path starting with
    ``/`` — we strip anything that looks like an open redirect.

    HEAD requests are accepted (RFC 9110 — any GET-supporting resource
    must accept HEAD) but they MUST NOT mutate state, so the cookie is
    skipped. Browsers + uptime monitors + link-checkers stop logging
    405s without flipping a probing user's locale by accident.

    The cookie is scoped to ``settings.platform_cookie_domain`` (e.g.
    ``.assoluto.eu``) when set, so a locale picked on the apex carries
    over to tenant subdomains. Single-host dev (no apex configured)
    falls back to a host-only cookie, which is safe.
    """
    from app.i18n import COOKIE_MAX_AGE, COOKIE_NAME, supported_locale_list

    supported = supported_locale_list(settings.supported_locales)
    chosen = lang.strip().lower() if lang else settings.default_locale
    if chosen not in supported:
        chosen = settings.default_locale

    safe_next = _safe_next_path(next)
    response = RedirectResponse(url=safe_next, status_code=status.HTTP_303_SEE_OTHER)

    # HEAD must not mutate state — return the redirect headers without
    # the Set-Cookie. (Caching layers will see the same Location for
    # both methods, which is what we want.) HeadMethodMiddleware rewrites
    # the verb to GET before routing, so the original verb lives in
    # ``scope["original_method"]`` — ``request.method`` is always "GET"
    # here (audit F-SEC-002/2026-05-09: the old check was dead code).
    if request.scope.get("original_method") == "HEAD":
        return response

    cookie_domain = (settings.platform_cookie_domain or "").strip()
    response.set_cookie(
        COOKIE_NAME,
        chosen,
        max_age=COOKIE_MAX_AGE,
        httponly=False,  # harmless JS-readable: users benefit from client-side checks
        samesite="lax",
        secure=settings.is_production,
        domain=cookie_domain or None,
    )
    return response


# ----------------------------------------------------------- invite accept


@router.get("/invite/accept", response_class=HTMLResponse)
async def invite_accept_form(
    request: Request,
    token: str,
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    try:
        tenant_id, contact_id = decode_invitation_token(
            settings.app_secret_key, token, max_age_seconds=INVITE_MAX_AGE_SECONDS
        )
    except InvalidInvitation:
        html = _templates(request).render(
            request,
            "auth/invite_accept.html",
            {
                "tenant": tenant,
                "token": token,
                "contact": None,
                "error": _t(request, "The invitation is invalid or has expired."),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=status.HTTP_400_BAD_REQUEST)

    if tenant_id != tenant.id:
        html = _templates(request).render(
            request,
            "auth/invite_accept.html",
            {
                "tenant": tenant,
                "token": token,
                "contact": None,
                "error": _t(request, "The invitation belongs to a different tenant."),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=status.HTTP_400_BAD_REQUEST)

    # Load the contact so we can show their name on the form.
    from sqlalchemy import select

    from app.models.customer import CustomerContact

    contact = (
        await db.execute(select(CustomerContact).where(CustomerContact.id == contact_id))
    ).scalar_one_or_none()

    if contact is None:
        html = _templates(request).render(
            request,
            "auth/invite_accept.html",
            {
                "tenant": tenant,
                "token": token,
                "contact": None,
                "error": "Kontakt neexistuje.",
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=status.HTTP_404_NOT_FOUND)

    html = _templates(request).render(
        request,
        "auth/invite_accept.html",
        {
            "tenant": tenant,
            "token": token,
            "contact": contact,
            "error": None,
            "notice": None,
        },
    )
    return HTMLResponse(html)


@router.post("/invite/accept", response_class=HTMLResponse)
@rate_limit("10/15 minutes")
async def invite_accept_submit(
    request: Request,
    token: str = Form(...),
    password: str = Form(...),
    password_confirm: str = Form(...),
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    if password != password_confirm:
        html = _templates(request).render(
            request,
            "auth/invite_accept.html",
            {
                "tenant": tenant,
                "token": token,
                "contact": None,
                "error": _t(request, "Passwords do not match."),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=status.HTTP_400_BAD_REQUEST)

    try:
        tenant_id, contact_id = decode_invitation_token(
            settings.app_secret_key,
            token,
            max_age_seconds=INVITE_MAX_AGE_SECONDS,
        )
    except InvalidInvitation:
        html = _templates(request).render(
            request,
            "auth/invite_accept.html",
            {
                "tenant": tenant,
                "token": token,
                "contact": None,
                "error": _t(request, "The invitation is invalid or has expired."),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=status.HTTP_400_BAD_REQUEST)

    if tenant_id != tenant.id:
        html = _templates(request).render(
            request,
            "auth/invite_accept.html",
            {
                "tenant": tenant,
                "token": token,
                "contact": None,
                "error": _t(request, "The invitation belongs to a different tenant."),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=status.HTTP_400_BAD_REQUEST)

    try:
        contact = await accept_invitation(
            db,
            tenant_id=tenant_id,
            contact_id=contact_id,
            password=password,
        )
    except InvalidInvitation as exc:
        html = _templates(request).render(
            request,
            "auth/invite_accept.html",
            {
                "tenant": tenant,
                "token": token,
                "contact": None,
                "error": str(exc),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=status.HTTP_400_BAD_REQUEST)

    # Auto-login after successful acceptance.
    login = LoginResult(
        principal_type="contact",
        principal_id=contact.id,
        tenant_id=contact.tenant_id,
        customer_id=contact.customer_id,
        full_name=contact.full_name,
        email=contact.email,
        session_version=contact.session_version,
    )
    response = _login_redirect(request)
    _persist_session(request, response, settings, login)
    return response


# -------------------------------------------------------- staff invite


@router.get("/invite/staff", response_class=HTMLResponse)
async def staff_invite_form(
    request: Request,
    token: str,
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    from sqlalchemy import select

    from app.models.user import User

    try:
        tenant_id, user_id = decode_staff_invite_token(
            settings.app_secret_key, token, max_age_seconds=INVITE_MAX_AGE_SECONDS
        )
    except InvalidInvitation:
        html = _templates(request).render(
            request,
            "auth/staff_invite_accept.html",
            {
                "tenant": tenant,
                "token": token,
                "user": None,
                "error": _t(request, "The invitation is invalid or has expired."),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    if tenant_id != tenant.id:
        html = _templates(request).render(
            request,
            "auth/staff_invite_accept.html",
            {
                "tenant": tenant,
                "token": token,
                "user": None,
                "error": _t(request, "The invitation belongs to a different tenant."),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()

    html = _templates(request).render(
        request,
        "auth/staff_invite_accept.html",
        {
            "tenant": tenant,
            "token": token,
            "user": user,
            "error": None,
            "notice": None,
        },
    )
    return HTMLResponse(html)


@router.post("/invite/staff", response_class=HTMLResponse)
@rate_limit("10/15 minutes")
async def staff_invite_submit(
    request: Request,
    token: str = Form(...),
    password: str = Form(...),
    password_confirm: str = Form(...),
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    if password != password_confirm:
        html = _templates(request).render(
            request,
            "auth/staff_invite_accept.html",
            {
                "tenant": tenant,
                "token": token,
                "user": None,
                "error": _t(request, "Passwords do not match."),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    try:
        tenant_id, user_id = decode_staff_invite_token(
            settings.app_secret_key, token, max_age_seconds=INVITE_MAX_AGE_SECONDS
        )
    except InvalidInvitation as exc:
        html = _templates(request).render(
            request,
            "auth/staff_invite_accept.html",
            {
                "tenant": tenant,
                "token": token,
                "user": None,
                "error": str(exc),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    if tenant_id != tenant.id:
        return HTMLResponse("Tenant mismatch", status_code=400)

    try:
        user = await accept_staff_invite(
            db, tenant_id=tenant_id, user_id=user_id, password=password
        )
    except InvalidInvitation as exc:
        html = _templates(request).render(
            request,
            "auth/staff_invite_accept.html",
            {
                "tenant": tenant,
                "token": token,
                "user": None,
                "error": str(exc),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    # Auto-login the newly activated staff user.
    login = LoginResult(
        principal_type="user",
        principal_id=user.id,
        tenant_id=user.tenant_id,
        customer_id=None,
        full_name=user.full_name,
        email=user.email,
        session_version=user.session_version,
    )
    response = _login_redirect(request)
    _persist_session(request, response, settings, login)
    return response


# ------------------------------------------------------ password reset


@router.get("/auth/password-reset", response_class=HTMLResponse)
async def password_reset_request_form(
    request: Request,
    tenant: Tenant = Depends(get_current_tenant),
    settings: Settings = Depends(get_settings),
) -> Response:
    # Users already signed in to THIS tenant change their password via
    # the profile page — the public reset flow exists only for "I
    # forgot my password" visitors. A dead cookie counts as "no session"
    # here for the same reason as on /auth/login.
    if await resolve_signed_in(request, tenant, settings) is not None:
        return RedirectResponse(url="/app/admin/profile", status_code=status.HTTP_303_SEE_OTHER)
    response = HTMLResponse(
        _templates(request).render(
            request,
            "auth/password_reset_request.html",
            {"tenant": tenant, "error": None, "notice": None},
        )
    )
    clear_dead_session(request, response)
    return response


@router.post("/auth/password-reset", response_class=HTMLResponse)
@rate_limit("5/15 minutes")
async def password_reset_request_submit(
    request: Request,
    background_tasks: BackgroundTasks,
    email: str = Form(...),
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    """Always respond with a generic success page to avoid email enumeration.

    The actual e-mail is only sent if the address matches an active
    principal. Otherwise we just log and return success.
    """
    from app.security.email_throttle import PASSWORD_RESET_THROTTLE

    match = await find_principal_by_email(db, email)
    # Per-email throttle is checked BEFORE doing the token + queue work
    # so an attacker cycling source IPs still can't force 10 reset
    # mails into a victim's inbox. The response below is identical
    # regardless of throttle or account existence, keeping the email-
    # enumeration defence intact.
    email_allowed = PASSWORD_RESET_THROTTLE.allow(email)
    if match is not None and email_allowed:
        principal_type, row = match
        reset_token = create_password_reset_token(
            settings.app_secret_key,
            tenant_id=tenant.id,
            principal_type=principal_type,
            principal_id=row.id,
            session_version=row.session_version,
        )
        from app.urls import tenant_base_url

        reset_url = (
            f"{tenant_base_url(settings, tenant)}/auth/password-reset/confirm?token={reset_token}"
        )
        sender = request.app.state.email_sender
        from app.services.customer_service import get_customer
        from app.services.locale_service import resolve_email_locale
        from app.tasks.email_tasks import send_password_reset

        # For a customer contact, also look at the customer-level default
        # (lets a tenant admin set an EN default for a US customer without
        # having to flip each contact's row).
        customer = None
        if principal_type == "contact":
            from app.models.customer import CustomerContact

            assert isinstance(row, CustomerContact)  # narrow for mypy
            customer = await get_customer(db, row.customer_id)
        locale = resolve_email_locale(
            recipient=row, customer=customer, tenant=tenant, settings=settings
        )

        # Release the DB connection before the SMTP work: FastAPI runs
        # background tasks BEFORE dependency cleanup, so without this the
        # session would sit "idle in transaction" for the whole send
        # (audit BE-08; CLAUDE.md §2).
        await db.commit()
        background_tasks.add_task(
            send_password_reset,
            sender,
            to=row.email,
            tenant_name=tenant.name,
            full_name=row.full_name,
            reset_url=reset_url,
            locale=locale,
        )

    html = _templates(request).render(
        request,
        "auth/password_reset_request.html",
        {
            "tenant": tenant,
            "error": None,
            "notice": "Pokud adresa existuje, odeslali jsme odkaz na obnovu hesla.",
        },
    )
    return HTMLResponse(html)


@router.get("/auth/password-reset/confirm", response_class=HTMLResponse)
async def password_reset_confirm_form(
    request: Request,
    token: str,
    tenant: Tenant = Depends(get_current_tenant),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    try:
        tenant_id, _pt, _pid, _sv = decode_password_reset_token(
            settings.app_secret_key,
            token,
            max_age_seconds=PASSWORD_RESET_MAX_AGE_SECONDS,
        )
    except InvalidInvitation:
        html = _templates(request).render(
            request,
            "auth/password_reset_confirm.html",
            {
                "tenant": tenant,
                "token": token,
                "error": _t(request, "The link is invalid or has expired."),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    if tenant_id != tenant.id:
        return HTMLResponse("Tenant mismatch", status_code=400)

    html = _templates(request).render(
        request,
        "auth/password_reset_confirm.html",
        {"tenant": tenant, "token": token, "error": None, "notice": None},
    )
    return HTMLResponse(html)


@router.post("/auth/password-reset/confirm", response_class=HTMLResponse)
@rate_limit("10/15 minutes")
async def password_reset_confirm_submit(
    request: Request,
    token: str = Form(...),
    password: str = Form(...),
    password_confirm: str = Form(...),
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    if password != password_confirm:
        html = _templates(request).render(
            request,
            "auth/password_reset_confirm.html",
            {
                "tenant": tenant,
                "token": token,
                "error": _t(request, "Passwords do not match."),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    try:
        tenant_id, principal_type, principal_id, token_sv = decode_password_reset_token(
            settings.app_secret_key,
            token,
            max_age_seconds=PASSWORD_RESET_MAX_AGE_SECONDS,
        )
    except InvalidInvitation as exc:
        html = _templates(request).render(
            request,
            "auth/password_reset_confirm.html",
            {
                "tenant": tenant,
                "token": token,
                "error": str(exc),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    if tenant_id != tenant.id:
        return HTMLResponse("Tenant mismatch", status_code=400)

    try:
        reset_email = await reset_password_with_token(
            db,
            tenant_id=tenant_id,
            principal_type=principal_type,
            principal_id=principal_id,
            new_password=password,
            token_session_version=token_sv,
        )
    except InvalidInvitation as exc:
        html = _templates(request).render(
            request,
            "auth/password_reset_confirm.html",
            {
                "tenant": tenant,
                "token": token,
                "error": str(exc),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    # The reset link proved who this is: let them sign in from here even
    # while somebody else keeps the account's login throttle full.
    from app.security import login_throttle
    from app.security.rate_limit import _client_ip as real_client_ip

    login_throttle.remember_success(
        login_throttle.account_key(str(tenant.id), reset_email), real_client_ip(request)
    )
    return RedirectResponse(
        url="/auth/login?notice=password_reset",
        status_code=303,
    )
