"""Tenant admin routes: staff user management + self-service profile."""

from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.deps import Principal, get_db, require_tenant_staff
from app.i18n import t as _t
from app.models.enums import UserRole
from app.models.user import User
from app.security.csrf import verify_csrf
from app.security.email_address import InvalidEmailAddress, normalize_email
from app.security.email_throttle import tenant_may_invite
from app.security.rate_limit import limit as rate_limit
from app.services import audit_service, sla_service
from app.services.audit_service import ActorInfo, actor_from_principal
from app.services.auth_service import (
    InvalidCredentials,
    InvalidInvitation,
    change_user_password,
    create_staff_invite_token,
    invite_tenant_staff,
)
from app.services.locale_service import resolve_email_locale
from app.services.notification_prefs import (
    NotificationPrefs,
    NotificationSide,
    parse_form,
    prefs_for_user,
)
from app.services.price_note import MAX_LENGTH as PRICE_NOTE_MAX_LENGTH
from app.services.price_note import SETTINGS_KEY as PRICE_NOTE_SETTINGS_KEY
from app.services.price_note import normalize_price_note, tenant_price_note
from app.services.reply_address import SETTINGS_KEY as REPLY_TO_SETTINGS_KEY
from app.services.reply_address import configured_reply_to
from app.services.vat_settings import (
    DEFAULT_PRICE_BASIS,
    PRICE_BASES,
    PRICE_BASIS_KEY,
    VAT_RATE_KEY,
    VAT_RATES,
    suggested_price_note,
    tenant_price_basis,
    tenant_vat_rate,
)
from app.tasks.email_tasks import send_staff_invitation
from app.timezones import (
    CURATED_TIMEZONES,
    local_today,
    normalize_timezone,
    request_tz,
    tenant_timezone_name,
    timezone_choices,
)
from app.timezones import SETTINGS_KEY as TIMEZONE_SETTINGS_KEY

router = APIRouter(prefix="/app/admin", tags=["tenant-admin"], dependencies=[Depends(verify_csrf)])


def _templates(request: Request):
    return request.app.state.templates


def _tenant(request: Request):
    tenant = getattr(request.state, "tenant", None)
    if tenant is None:
        raise HTTPException(status_code=500, detail="Tenant not resolved")
    return tenant


def _require_tenant_admin(principal: Principal) -> None:
    if principal.role != UserRole.TENANT_ADMIN.value:
        raise HTTPException(
            status_code=403,
            detail="Tenant admin required",
        )


def _users_redirect(*, notice: str | None = None, error: str | None = None) -> RedirectResponse:
    key, message = ("error", error) if error is not None else ("notice", notice or "")
    return RedirectResponse(url=f"/app/admin/users?{key}={quote(message or '')}", status_code=303)


def invite_cap_message(request: Request) -> str:
    """Shown when the supplier used up its daily invitations (F-SEC-005)."""
    return _t(
        request,
        "Your company has reached today's limit for invitations. Try again tomorrow, "
        "or write to us if you need to invite more people.",
    )


async def _other_active_admins_exist(db: AsyncSession, *, exclude_user_id: UUID) -> bool:
    """Return True iff at least one OTHER *usable* TENANT_ADMIN exists in
    the current tenant (RLS-scoped session). Used to block the last-admin
    self-lockout in disable / role-change / self-erase paths.

    "Usable" = active AND able to log in (``password_hash IS NOT NULL``).
    LOGIC-9: an invited-but-never-accepted admin and a platform
    operator's support-access user (both have no password) used to
    count, so the real owner could demote or erase themselves and leave
    the tenant with nobody able to administer — or pay for — it.
    """
    result = await db.execute(
        select(User.id).where(
            User.role == UserRole.TENANT_ADMIN,
            User.is_active.is_(True),
            User.password_hash.is_not(None),
            User.id != exclude_user_id,
        )
    )
    return result.first() is not None


async def _reactivation_refusal(
    request: Request, db: AsyncSession, *, row, tenant_id: UUID, metric: str
) -> str | None:
    """Why an inactive user/contact may NOT be switched back on, or None.

    LOGIC-8 / Codex-9: plan caps were checked only at invite time and
    usage counts active rows, so "disable → invite a replacement →
    reactivate" stretched any cap indefinitely. Every inactive→active
    transition now passes the same gate as an invite. A GDPR-erased row
    is a tombstone and never comes back.
    """
    from app.platform.usage import PlanLimitExceeded, ensure_within_limit

    if "_gdpr_erased_at" in (row.notification_prefs or {}):
        return _t(request, "This account was erased (GDPR) and cannot be reactivated.")
    try:
        await ensure_within_limit(db, tenant_id=tenant_id, metric=metric)
    except PlanLimitExceeded as exc:
        return _t(
            request,
            "Your plan allows {limit} — reactivating would exceed it. "
            "Disable someone else first or upgrade the plan.",
        ).format(limit=exc.limit)
    return None


# --------------------------------------------------------------- users


@router.get("/users", response_class=HTMLResponse)
async def users_index(
    request: Request,
    notice: str | None = None,
    error: str | None = None,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Render the team users table.

    We additionally flag any User row that's reached here via the
    platform-admin ``support-access`` opt-in — those rows have
    ``password_hash IS NULL`` (login goes through the platform
    session handoff, never the tenant login form), which the template
    would otherwise misrender as 'pending invite'. Detection goes
    through the platform membership table when FEATURE_PLATFORM is on.
    """
    _require_tenant_admin(principal)
    result = await db.execute(select(User).order_by(User.full_name))
    users = list(result.scalars().all())

    # Build a lookup of user_ids that are actually platform-support
    # attachments rather than pending tenant invites.
    support_user_ids: set = set()
    app_settings = request.app.state.settings
    if app_settings.feature_platform and users:
        from sqlalchemy import text as _sql_text

        # Bypass RLS so we can read the platform table (platform_tenant_memberships
        # lives outside the tenant-scoped schema). Using ``set_config`` rather
        # than a separate engine keeps us on the same transaction.
        rows = (
            await db.execute(
                _sql_text(
                    "SELECT user_id FROM platform_tenant_memberships "
                    "WHERE access_type = 'support' "
                    "AND tenant_id = :tid "
                    "AND user_id = ANY(:ids)"
                ),
                {
                    "tid": str(principal.tenant_id),
                    "ids": [str(u.id) for u in users],
                },
            )
        ).all()
        support_user_ids = {str(r.user_id) for r in rows}

    html = _templates(request).render(
        request,
        "admin/users.html",
        {
            "principal": principal,
            "tenant": _tenant(request),
            "users": users,
            "support_user_ids": support_user_ids,
            "error": error,
            "notice": notice,
        },
    )
    return HTMLResponse(html)


@router.post("/users/invite", response_class=HTMLResponse)
@rate_limit("60/hour")
async def users_invite(
    request: Request,
    background_tasks: BackgroundTasks,
    email: str = Form(...),
    full_name: str = Form(...),
    role: str = Form("tenant_staff"),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    _require_tenant_admin(principal)

    try:
        role_enum = UserRole(role)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid role") from None

    # Explicit uniqueness check BEFORE insert — keeps the session alive
    # so we can re-render the page on conflict. Relying on IntegrityError
    # would taint the open transaction.
    try:
        normalized_email = normalize_email(email)
    except InvalidEmailAddress:
        return _users_redirect(error=_t(request, "Email address is not valid."))
    dup = (
        await db.execute(select(User).where(User.email == normalized_email))
    ).scalar_one_or_none()
    if dup is not None:
        result = await db.execute(select(User).order_by(User.full_name))
        users = list(result.scalars().all())
        html = _templates(request).render(
            request,
            "admin/users.html",
            {
                "principal": principal,
                "tenant": _tenant(request),
                "users": users,
                "error": _t(request, "A user with this email already exists."),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    if not tenant_may_invite(
        principal.tenant_id, getattr(request.state, "subscription_status", None)
    ):
        return _users_redirect(error=invite_cap_message(request))

    user = await invite_tenant_staff(
        db,
        tenant_id=principal.tenant_id,
        email=normalized_email,
        full_name=full_name,
        role=role_enum,
        audit_actor=actor_from_principal(principal),
    )

    # Explicit commit before scheduling the email task — the background
    # task's fresh session must see the just-written User row. See
    # CLAUDE.md "BackgroundTasks + explicit commit".
    await db.commit()
    settings = request.app.state.settings
    token = create_staff_invite_token(
        settings.app_secret_key,
        tenant_id=principal.tenant_id,
        user_id=user.id,
    )
    sender = request.app.state.email_sender
    tenant = _tenant(request)
    from app.urls import tenant_base_url

    invite_url = f"{tenant_base_url(settings, tenant)}/invite/staff?token={token}"
    locale = resolve_email_locale(recipient=user, tenant=tenant, settings=settings)
    background_tasks.add_task(
        send_staff_invitation,
        sender,
        to=user.email,
        tenant_name=tenant.name,
        invitee_name=user.full_name,
        invite_url=invite_url,
        locale=locale,
    )

    return RedirectResponse(url="/app/admin/users", status_code=303)


@router.post("/users/{user_id}/disable", response_class=HTMLResponse)
async def users_disable(
    user_id: UUID,
    request: Request,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    _require_tenant_admin(principal)

    target = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    if target.id == principal.id:
        return _users_redirect(
            error=_t(request, "You cannot deactivate your own account. Ask another administrator.")
        )
    # Last-admin guard: disabling the only remaining active admin would
    # brick the admin UI for the whole tenant. Make the operator promote
    # someone else first.
    if target.role == UserRole.TENANT_ADMIN and not await _other_active_admins_exist(
        db, exclude_user_id=target.id
    ):
        return RedirectResponse(
            url=(
                "/app/admin/users?error="
                + quote(
                    _t(
                        request,
                        "Cannot disable the last administrator — promote someone else first.",
                    )
                )
            ),
            status_code=303,
        )
    target.is_active = False
    target.session_version += 1  # kick out existing sessions
    await db.flush()
    await audit_service.record(
        db,
        action="user.disabled",
        entity_type="user",
        entity_id=target.id,
        entity_label=target.email,
        actor=actor_from_principal(principal),
    )
    return RedirectResponse(
        url=f"/app/admin/users?notice={quote(_t(request, 'User disabled.'))}",
        status_code=303,
    )


@router.post("/users/{user_id}/reactivate", response_class=HTMLResponse)
async def users_reactivate(
    user_id: UUID,
    request: Request,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    _require_tenant_admin(principal)
    target = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    if not target.is_active:
        refusal = await _reactivation_refusal(
            request, db, row=target, tenant_id=principal.tenant_id, metric="users"
        )
        if refusal is not None:
            return RedirectResponse(url=f"/app/admin/users?error={quote(refusal)}", status_code=303)
    target.is_active = True
    await db.flush()
    await audit_service.record(
        db,
        action="user.reactivated",
        entity_type="user",
        entity_id=target.id,
        entity_label=target.email,
        actor=actor_from_principal(principal),
    )
    return RedirectResponse(
        url=f"/app/admin/users?notice={quote(_t(request, 'User reactivated.'))}",
        status_code=303,
    )


@router.get("/users/{user_id}/edit", response_class=HTMLResponse)
async def users_edit_form(
    user_id: UUID,
    request: Request,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    _require_tenant_admin(principal)
    target = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    html = _templates(request).render(
        request,
        "admin/user_edit.html",
        {
            "principal": principal,
            "tenant": _tenant(request),
            "user": target,
            "notification_prefs": prefs_for_user(target).to_dict(),
            "error": None,
        },
    )
    return HTMLResponse(html)


@router.post("/users/{user_id}/edit", response_class=HTMLResponse)
async def users_edit(
    user_id: UUID,
    request: Request,
    full_name: str = Form(...),
    role: str = Form(...),
    preferred_locale: str = Form(""),
    events: list[str] = Form(default=[]),
    scope: str = Form(""),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    _require_tenant_admin(principal)
    target = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")

    cleaned_name = (full_name or "").strip()
    if not cleaned_name:
        html = _templates(request).render(
            request,
            "admin/user_edit.html",
            {
                "principal": principal,
                "tenant": _tenant(request),
                "user": target,
                "notification_prefs": prefs_for_user(target).to_dict(),
                "error": _t(request, "Name cannot be empty."),
            },
        )
        return HTMLResponse(html, status_code=400)

    try:
        role_enum = UserRole(role)
    except ValueError:
        raise HTTPException(status_code=400, detail="Unknown role") from None
    if role_enum not in (UserRole.TENANT_STAFF, UserRole.TENANT_ADMIN):
        raise HTTPException(status_code=400, detail="Role not assignable") from None

    # Demoting yourself would brick the admin UI — block it. Promoting
    # others is fine. Role swaps on other admins are also fine.
    if target.id == principal.id and role_enum != UserRole.TENANT_ADMIN:
        return _users_redirect(
            error=_t(
                request,
                "You cannot take the administrator role away from yourself. "
                "Ask another administrator.",
            )
        )
    # Last-admin guard: demoting the only remaining active admin would
    # brick the admin UI. Catches the case where the principal is editing
    # someone else (their own self-demote already guarded above).
    if (
        target.role == UserRole.TENANT_ADMIN
        and role_enum != UserRole.TENANT_ADMIN
        and not await _other_active_admins_exist(db, exclude_user_id=target.id)
    ):
        html = _templates(request).render(
            request,
            "admin/user_edit.html",
            {
                "principal": principal,
                "tenant": _tenant(request),
                "user": target,
                "notification_prefs": prefs_for_user(target).to_dict(),
                "error": _t(
                    request,
                    "Cannot demote the last administrator — promote someone else first.",
                ),
            },
        )
        return HTMLResponse(html, status_code=400)

    role_changed = target.role != role_enum
    name_before = target.full_name
    role_before = target.role.value
    target.full_name = cleaned_name
    target.role = role_enum
    target.preferred_locale = _normalise_locale(preferred_locale)
    # Parsed against the *new* role so promoting someone to Administrator
    # and widening their notifications in the same submit behaves as the
    # form showed it.
    target.notification_prefs = parse_form(
        side=NotificationSide.STAFF,
        role=role_enum,
        selected_events=events,
        scope=scope,
    ).to_dict()
    await db.flush()
    await audit_service.record(
        db,
        action="user.role_changed" if role_changed else "user.profile_updated",
        entity_type="user",
        entity_id=target.id,
        entity_label=target.email,
        actor=actor_from_principal(principal),
        before={"full_name": name_before, "role": role_before},
        after={"full_name": cleaned_name, "role": role_enum.value},
    )
    return RedirectResponse(
        url=f"/app/admin/users?notice={quote(_t(request, 'Changes saved.'))}",
        status_code=303,
    )


def _normalise_locale(raw: str) -> str | None:
    """Accept only supported short codes; blank/unknown → NULL (inherit)."""
    from app.config import get_settings
    from app.i18n import supported_locale_list

    code = (raw or "").strip().lower().split("-", 1)[0]
    if not code:
        return None
    supported = supported_locale_list(get_settings().supported_locales)
    return code if code in supported else None


@router.post("/users/{user_id}/resend-invite", response_class=HTMLResponse)
async def users_resend_invite(
    user_id: UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Re-send the staff-invite email for a user who hasn't accepted yet.

    Only valid when ``password_hash IS NULL``; users with a password
    should go through the forgot-password flow instead.
    """
    from app.config import get_settings as _get_settings
    from app.urls import tenant_base_url as _tenant_base_url

    _require_tenant_admin(principal)
    target = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    if target.password_hash:
        return RedirectResponse(
            url=(
                "/app/admin/users?error="
                + quote(
                    _t(request, "This user already has a password; use a password reset instead.")
                )
            ),
            status_code=303,
        )

    from app.security.email_throttle import INVITE_RESEND_THROTTLE

    if not INVITE_RESEND_THROTTLE.allow(target.email) or not tenant_may_invite(
        principal.tenant_id, getattr(request.state, "subscription_status", None)
    ):
        return RedirectResponse(
            url=(
                "/app/admin/users?error="
                + quote(
                    _t(
                        request,
                        "Too many invitations sent recently. Try again later.",
                    )
                )
            ),
            status_code=303,
        )

    tenant = _tenant(request)
    settings = _get_settings()
    invite_token = create_staff_invite_token(
        settings.app_secret_key,
        user_id=target.id,
        tenant_id=tenant.id,
    )
    invite_url = f"{_tenant_base_url(settings, tenant)}/invite/staff?token={invite_token}"

    await db.commit()

    locale = resolve_email_locale(recipient=target, tenant=tenant, settings=settings)
    # Same reason as the platform reset path: blocking SMTP must not run
    # on the event loop of a single-worker app.
    background_tasks.add_task(
        send_staff_invitation,
        request.app.state.email_sender,
        to=target.email,
        tenant_name=tenant.name,
        invitee_name=target.full_name,
        invite_url=invite_url,
        locale=locale,
    )

    return RedirectResponse(
        url=f"/app/admin/users?notice={quote(_t(request, 'Invitation resent.'))}",
        status_code=303,
    )


# -------------------------------------------------------------- profile


async def _profile_context(
    request: Request,
    principal: Principal,
    db: AsyncSession,
    *,
    error: str | None = None,
    notice: str | None = None,
) -> dict:
    """Context for ``admin/profile.html``.

    Every render — happy path and each validation error — goes through
    here. The page grew a second form (notification preferences) whose
    macro dereferences its context variable, so a re-render that forgot
    to pass it raised ``UndefinedError`` instead of showing the user
    their validation message.
    """
    user_row = (await db.execute(select(User).where(User.id == principal.id))).scalar_one_or_none()
    return {
        "principal": principal,
        "tenant": _tenant(request),
        "user_preferred_locale": user_row.preferred_locale if user_row else None,
        "notification_prefs": (
            prefs_for_user(user_row)
            if user_row
            else NotificationPrefs.defaults(NotificationSide.STAFF, principal.role)
        ).to_dict(),
        "error": error,
        "notice": notice,
    }


@router.get("/profile", response_class=HTMLResponse)
async def profile_form(
    request: Request,
    saved: int = 0,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    html = _templates(request).render(
        request,
        "admin/profile.html",
        await _profile_context(
            request,
            principal,
            db,
            notice=_t(request, "Profile saved.") if saved else None,
        ),
    )
    return HTMLResponse(html)


@router.post("/profile", response_class=HTMLResponse)
async def profile_update(
    request: Request,
    full_name: str = Form(...),
    preferred_locale: str = Form(""),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    full_name = (full_name or "").strip()
    if not full_name:
        html = _templates(request).render(
            request,
            "admin/profile.html",
            await _profile_context(
                request, principal, db, error=_t(request, "Name cannot be empty.")
            ),
        )
        return HTMLResponse(html, status_code=400)
    user = (await db.execute(select(User).where(User.id == principal.id))).scalar_one()
    user.full_name = full_name
    user.preferred_locale = _normalise_locale(preferred_locale)
    await db.flush()
    await db.commit()
    # Redirect so the header badge picks up the new name on its own render.
    return RedirectResponse(url="/app/admin/profile?saved=1", status_code=303)


@router.post("/profile/notifications", response_class=HTMLResponse)
async def profile_notifications_update(
    request: Request,
    events: list[str] = Form(default=[]),
    scope: str = Form(""),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Save the signed-in staff member's own notification preferences.

    A separate endpoint from ``/profile`` on purpose: the account form's
    "name cannot be empty" re-render would otherwise silently drop every
    checkbox on the page.
    """
    user = (await db.execute(select(User).where(User.id == principal.id))).scalar_one()
    user.notification_prefs = parse_form(
        side=NotificationSide.STAFF,
        role=user.role,
        selected_events=events,
        scope=scope,
    ).to_dict()
    await db.flush()
    await db.commit()
    return RedirectResponse(
        url="/app/admin/profile?notice=" + quote(_t(request, "Notification settings saved.")),
        status_code=303,
    )


@router.post("/profile/password", response_class=HTMLResponse)
async def profile_change_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    new_password_confirm: str = Form(...),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    if new_password != new_password_confirm:
        html = _templates(request).render(
            request,
            "admin/profile.html",
            await _profile_context(
                request, principal, db, error=_t(request, "New passwords do not match.")
            ),
        )
        return HTMLResponse(html, status_code=400)

    user = (await db.execute(select(User).where(User.id == principal.id))).scalar_one()

    try:
        await change_user_password(
            db,
            user=user,
            current_password=current_password,
            new_password=new_password,
            audit_actor=actor_from_principal(principal),
        )
    except InvalidCredentials as exc:
        html = _templates(request).render(
            request,
            "admin/profile.html",
            await _profile_context(request, principal, db, error=str(exc)),
        )
        return HTMLResponse(html, status_code=400)

    # session_version got bumped — the current cookie is now stale. Force
    # a fresh login.
    response = RedirectResponse(url="/auth/login", status_code=303)
    from app.security.session import clear_session

    clear_session(response)
    return response


# ------------------------------------------------------------- GDPR


@router.get("/profile/export")
async def profile_export(
    request: Request,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """GDPR Art. 20 portability — return every piece of personal data
    we hold about this tenant staff user in a single JSON download.
    """
    from fastapi.responses import JSONResponse

    from app.services.gdpr_service import export_for_user

    user = (await db.execute(select(User).where(User.id == principal.id))).scalar_one()
    payload = await export_for_user(db, user=user)
    filename = f"assoluto-export-{user.email}-{local_today(request_tz(request)).isoformat()}.json"
    return JSONResponse(
        payload,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/export")
async def tenant_data_export(
    request: Request,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Download the whole tenant as one ZIP — the "leave whenever you
    like" promise the Terms already make.

    Tenant-admin only: this is every order, customer, contact and
    uploaded drawing in the account, so it is a strictly higher bar than
    the per-person GDPR export above (which returns only the caller's
    own data and is open to any staff member).
    """
    _require_tenant_admin(principal)

    from fastapi.responses import StreamingResponse

    from app.services.tenant_export_service import STREAM_CHUNK_BYTES, build_tenant_export_file

    tenant = request.state.tenant
    # The archive is spooled to a temp file (not RAM) and streamed back in
    # chunks — a tenant with gigabytes of drawings must not OOM the
    # single worker (audit BE-16).
    export_file = await build_tenant_export_file(db, tenant_slug=tenant.slug)

    try:
        await audit_service.record(
            db,
            action="tenant.data_exported",
            entity_type="tenant",
            entity_id=tenant.id,
            entity_label=tenant.slug,
            actor=actor_from_principal(principal),
            tenant_id=tenant.id,
        )
        await db.commit()
    except BaseException:
        export_file.close()
        raise

    async def _chunks():
        import anyio

        try:
            while True:
                chunk = await anyio.to_thread.run_sync(export_file.read, STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                yield chunk
        finally:
            export_file.close()

    filename = f"assoluto-{tenant.slug}-{local_today(request_tz(request)).isoformat()}.zip"
    return StreamingResponse(
        _chunks(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/profile/delete")
async def profile_delete(
    request: Request,
    password: str = Form(...),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """GDPR Art. 17 erasure — anonymise this staff user's PII.

    Password-confirmed so a hijacked session can't trigger deletion.
    The row is NOT dropped; it's kept with nulled-out PII so orders,
    audit events and status history stay intact but no longer carry
    the data subject's identifying information.
    """
    from app.security.passwords import verify_password
    from app.security.session import clear_session
    from app.services.audit_service import actor_from_principal
    from app.services.audit_service import record as audit_record
    from app.services.gdpr_service import erase_user

    user = (await db.execute(select(User).where(User.id == principal.id))).scalar_one()
    if not user.password_hash or not verify_password(password, user.password_hash):
        return RedirectResponse(
            url=(
                "/app/admin/profile?error="
                + quote(_t(request, "Password does not match — deletion cancelled."))
            ),
            status_code=303,
        )

    # Block the last remaining tenant admin from erasing themselves —
    # would leave the tenant without an admin. Operator has to
    # promote someone first.
    if user.role == UserRole.TENANT_ADMIN and not await _other_active_admins_exist(
        db, exclude_user_id=user.id
    ):
        return RedirectResponse(
            url=(
                "/app/admin/profile?error="
                + quote(
                    _t(
                        request,
                        "You're the last administrator — promote someone else first.",
                    )
                )
            ),
            status_code=303,
        )

    # See app/routers/me.py: audit_events is append-only, so the erased
    # subject's name and email must never be written onto the erasure
    # event itself. entity_id is a pseudonymous reference to a row that
    # is now anonymised.
    erased_actor = actor_from_principal(principal)
    if erased_actor.id == user.id:
        erased_actor = ActorInfo(type=erased_actor.type, id=erased_actor.id, label="(erased user)")
    await erase_user(db, user=user)
    await audit_record(
        db,
        action="user.gdpr_erased",
        entity_type="user",
        entity_id=user.id,
        entity_label=f"user {user.id}",
        actor=erased_actor,
        tenant_id=user.tenant_id,
    )
    await db.commit()

    # Session cookie carries a stale session_version now — clear it
    # explicitly alongside the redirect.
    response = RedirectResponse(url="/auth/login?notice=account_deleted", status_code=303)
    clear_session(response)
    return response


# --------------------------------------------------------- tenant settings


def _render_tenant_settings(
    request: Request,
    principal: Principal,
    *,
    locale_code: str,
    timezone_name: str,
    price_note: str = "",
    vat_rate: str | None = None,
    price_basis: str = DEFAULT_PRICE_BASIS,
    reply_to_email: str = "",
    notice: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    html = _templates(request).render(
        request,
        "admin/tenant_settings.html",
        {
            "principal": principal,
            "tenant": _tenant(request),
            "tenant_default_locale": locale_code,
            "tenant_timezone": timezone_name,
            "price_note": price_note,
            "reply_to_email": reply_to_email,
            "price_note_max_length": PRICE_NOTE_MAX_LENGTH,
            "vat_rate": vat_rate or "",
            "price_basis": price_basis,
            "curated_timezones": CURATED_TIMEZONES,
            "other_timezones": [z for z in timezone_choices() if z not in CURATED_TIMEZONES],
            "notice": notice,
            "error": error,
        },
    )
    return HTMLResponse(html, status_code=400 if error else 200)


@router.get("/tenant-settings", response_class=HTMLResponse)
async def tenant_settings_form(
    request: Request,
    saved: int = 0,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Tenant-admin-only screen for portal-wide settings: the default
    email locale and the time zone every timestamp is displayed in."""
    _require_tenant_admin(principal)
    tenant = _tenant(request)
    # The current session's `request.state.tenant` is a snapshot captured
    # at request start — fine for reads. Pull the live row so we can
    # write to it on POST (below).
    settings_blob = tenant.settings or {}
    current_locale = str(settings_blob.get("default_locale") or "").lower() or "cs"
    return _render_tenant_settings(
        request,
        principal,
        locale_code=current_locale,
        timezone_name=tenant_timezone_name(tenant),
        price_note=tenant_price_note(tenant),
        vat_rate=tenant_vat_rate(tenant),
        price_basis=tenant_price_basis(tenant),
        reply_to_email=configured_reply_to(tenant) or "",
        notice=_t(request, "Saved.") if saved else None,
    )


@router.post("/tenant-settings", response_class=HTMLResponse)
async def tenant_settings_update(
    request: Request,
    default_locale: str = Form(...),
    timezone: str | None = Form(None),
    price_note: str | None = Form(None),
    vat_rate: str | None = Form(None),
    price_basis: str | None = Form(None),
    price_note_from_vat: str | None = Form(None),
    reply_to_email: str | None = Form(None),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    _require_tenant_admin(principal)
    from app.config import get_settings
    from app.i18n import supported_locale_list
    from app.models.tenant import Tenant

    settings = get_settings()
    supported = supported_locale_list(settings.supported_locales)
    code = (default_locale or "").strip().lower().split("-", 1)[0]
    if code not in supported:
        raise HTTPException(status_code=400, detail="Unsupported locale")

    tenant = _tenant(request)
    # VAT: absent or empty = leave it alone. There is no way back to "not
    # set": once the exports know, they should not forget.
    if (vat_rate and vat_rate not in VAT_RATES) or (price_basis and price_basis not in PRICE_BASES):
        raise HTTPException(status_code=400, detail="Unknown VAT setting")
    vat_after = vat_rate or tenant_vat_rate(tenant)
    basis_after = price_basis or tenant_price_basis(tenant)

    # ``timezone`` absent (an older form) = leave it alone; present but
    # not an IANA zone = refuse the whole save, nothing half-applied.
    tz_name: str | None = None
    if timezone is not None:
        tz_name = normalize_timezone(timezone)
        if tz_name is None:
            return _render_tenant_settings(
                request,
                principal,
                locale_code=code,
                timezone_name=tenant_timezone_name(tenant),
                price_note=normalize_price_note(price_note),
                vat_rate=vat_after,
                price_basis=basis_after,
                reply_to_email=(reply_to_email or "").strip(),
                error=_t(request, "Unknown time zone. Pick one from the list."),
            )

    # ``price_note`` absent (an older form) = leave it alone, like the zone.
    # Present-but-empty clears it; FastAPI turns an empty optional form
    # field into ``None``, so ask the (cached) form whether it was sent.
    note: str | None = None
    if price_note is not None or "price_note" in await request.form():
        note = normalize_price_note(price_note)
        if len(note) > PRICE_NOTE_MAX_LENGTH:
            return _render_tenant_settings(
                request,
                principal,
                locale_code=code,
                timezone_name=tz_name or tenant_timezone_name(tenant),
                price_note=note,
                vat_rate=vat_after,
                price_basis=basis_after,
                reply_to_email=(reply_to_email or "").strip(),
                error=_t(request, "The price note is too long."),
            )
    # Offered only while there is no note, so it can never replace one —
    # neither the text in this form nor one a colleague saved meanwhile.
    if price_note_from_vat and vat_after and not note and not tenant_price_note(tenant):
        note = suggested_price_note(vat_after, basis_after, code)

    # ``reply_to_email``: same absent / empty distinction as the note.
    reply_to: str | None = None
    if reply_to_email is not None or "reply_to_email" in await request.form():
        raw_reply_to = (reply_to_email or "").strip()
        try:
            reply_to = normalize_email(raw_reply_to) if raw_reply_to else ""
        except InvalidEmailAddress:
            return _render_tenant_settings(
                request,
                principal,
                locale_code=code,
                timezone_name=tz_name or tenant_timezone_name(tenant),
                price_note=note if note is not None else tenant_price_note(tenant),
                reply_to_email=raw_reply_to,
                vat_rate=vat_after,
                price_basis=basis_after,
                error=_t(request, "Email address is not valid."),
            )

    # Re-load the row under the current session so SQLAlchemy emits
    # the UPDATE. ``request.state.tenant`` is read-only for this purpose.
    row = (await db.execute(select(Tenant).where(Tenant.id == tenant.id))).scalar_one()
    current = dict(row.settings or {})
    before: dict[str, object] = {}
    after: dict[str, object] = {}
    locale_before = current.get("default_locale")
    current["default_locale"] = code
    if locale_before != code:
        before["default_locale"] = locale_before
        after["default_locale"] = code
    if tz_name is not None:
        tz_before = current.get(TIMEZONE_SETTINGS_KEY)
        current[TIMEZONE_SETTINGS_KEY] = tz_name
        if tz_before != tz_name:
            before[TIMEZONE_SETTINGS_KEY] = tz_before
            after[TIMEZONE_SETTINGS_KEY] = tz_name
    if note is not None:
        note_before = current.get(PRICE_NOTE_SETTINGS_KEY) or ""
        if note:
            current[PRICE_NOTE_SETTINGS_KEY] = note
        else:
            current.pop(PRICE_NOTE_SETTINGS_KEY, None)
        if note_before != note:
            before[PRICE_NOTE_SETTINGS_KEY] = note_before
            after[PRICE_NOTE_SETTINGS_KEY] = note
    chosen: dict[str, str] = {}
    if vat_after:
        chosen[VAT_RATE_KEY] = vat_after
    # "net" is the default; no need to record it before the rate is known.
    if vat_after or basis_after != DEFAULT_PRICE_BASIS:
        chosen[PRICE_BASIS_KEY] = basis_after
    for key, value in chosen.items():
        if current.get(key) != value:
            before[key] = current.get(key)
            after[key] = value
            current[key] = value
    if reply_to is not None:
        reply_to_before = current.get(REPLY_TO_SETTINGS_KEY) or ""
        if reply_to:
            current[REPLY_TO_SETTINGS_KEY] = reply_to
        else:
            current.pop(REPLY_TO_SETTINGS_KEY, None)
        if reply_to_before != reply_to:
            before[REPLY_TO_SETTINGS_KEY] = reply_to_before
            after[REPLY_TO_SETTINGS_KEY] = reply_to
    row.settings = current
    await db.flush()
    if after:
        await audit_service.record(
            db,
            action="tenant.settings_updated",
            entity_type="tenant",
            entity_id=tenant.id,
            entity_label=tenant.slug,
            actor=actor_from_principal(principal),
            before=before,
            after=after,
        )
    await db.commit()
    return RedirectResponse(url="/app/admin/tenant-settings?saved=1", status_code=303)


# --------------------------------------------------------------- audit log


AUDIT_PAGE_SIZE = 50

# Known entity_type values rendered in the filter dropdown. Kept tight
# so typos in the URL don't clutter the UI — unknown types still work
# via direct query-string access.
AUDIT_ENTITY_CHOICES: tuple[tuple[str, str], ...] = (
    ("", "All entities"),
    ("order", "Order"),
    ("customer", "Client"),
    ("product", "Product"),
    ("user", "User"),
)


@router.get("/audit", response_class=HTMLResponse)
async def audit_index(
    request: Request,
    entity_type: str | None = None,
    actor_id: str | None = None,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    q: str | None = None,
    page: int = 1,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """Render the audit-log viewer (staff-only)."""
    from app.services.audit_service import list_events

    entity_type_value = (entity_type or "").strip() or None
    actor_uuid: UUID | None = None
    if actor_id and actor_id.strip():
        try:
            actor_uuid = UUID(actor_id.strip())
        except ValueError:
            actor_uuid = None

    date_from: date | None = None
    if from_ and from_.strip():
        try:
            date_from = date.fromisoformat(from_.strip())
        except ValueError:
            date_from = None
    date_to: date | None = None
    if to and to.strip():
        try:
            date_to = date.fromisoformat(to.strip())
        except ValueError:
            date_to = None

    page = max(1, page)
    offset = (page - 1) * AUDIT_PAGE_SIZE

    events, total = await list_events(
        db,
        principal=principal,
        entity_type=entity_type_value,
        actor_id=actor_uuid,
        date_from=date_from,
        date_to=date_to,
        q=(q or None),
        limit=AUDIT_PAGE_SIZE,
        offset=offset,
        tz=request_tz(request),
    )
    total_pages = max(1, (total + AUDIT_PAGE_SIZE - 1) // AUDIT_PAGE_SIZE)
    order_numbers = await _audit_order_numbers(db, events)

    html = _templates(request).render(
        request,
        "admin/audit.html",
        {
            "principal": principal,
            "tenant": _tenant(request),
            "events": events,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "filters": {
                "entity_type": entity_type_value or "",
                "actor_id": actor_id or "",
                "from": from_ or "",
                "to": to or "",
                "q": q or "",
            },
            "date_from": date_from,
            "date_to": date_to,
            "entity_choices": AUDIT_ENTITY_CHOICES,
            "order_numbers": order_numbers,
            # Raw JSON of a change ("technical details") is for admins.
            "show_technical": principal.role == UserRole.TENANT_ADMIN.value,
        },
    )
    return HTMLResponse(html)


def _audit_order_refs(diff: object) -> set[UUID]:
    """Order ids referenced by an event diff (``order_id``,
    ``source_order_id``, … in ``before`` / ``after``)."""
    found: set[UUID] = set()
    if not isinstance(diff, dict):
        return found
    for side in (diff.get("before"), diff.get("after")):
        if not isinstance(side, dict):
            continue
        for key, value in side.items():
            if not (isinstance(key, str) and key.endswith("order_id")):
                continue
            try:
                found.add(UUID(str(value)))
            except ValueError:
                continue
    return found


async def _audit_order_numbers(db: AsyncSession, events: list) -> dict[str, str]:
    """``{order_id: order number}`` for every order a page of events names.

    The log shows "2026-000021" (a link) instead of a UUID (P2-5). One
    query per page; RLS keeps it to the tenant's own orders. An order
    that no longer exists keeps its raw id.
    """
    from app.models.order import Order

    ids: set[UUID] = set()
    for ev in events:
        ids |= _audit_order_refs(getattr(ev, "diff", None))
        if getattr(ev, "entity_type", None) == "order" and getattr(ev, "entity_id", None):
            ids.add(ev.entity_id)
    if not ids:
        return {}
    rows = await db.execute(select(Order.id, Order.number).where(Order.id.in_(ids)))
    return {str(oid): number for oid, number in rows.tuples().all()}


# ----------------------------------------------------------------- SLA


_SLA_TIMEFRAMES = {"30": 30, "90": 90, "365": 365}


def _heatmap_grid(cells: list[dict], weeks: list[date]) -> dict:
    """Pivot the flat cell list from ``sla_service.heatmap_data`` into a
    grid suitable for rendering.

    ``weeks`` is the full, continuous column axis
    (``sla_service.heatmap_weeks``) — a week without due orders is still
    a column, so the axis reads like a calendar.
    """
    rows_by_customer: dict[UUID, dict] = {}
    for cell in cells:
        cid = cell["customer_id"]
        row = rows_by_customer.get(cid)
        if row is None:
            row = {
                "customer_id": cid,
                "customer_name": cell["customer_name"],
                "cells": {},
            }
            rows_by_customer[cid] = row
        total = cell["total"]
        row["cells"][cell["week_start"]] = {
            "on_time": cell["on_time"],
            "late": cell["late"],
            "overdue": cell.get("overdue", 0),
            "total": total,
            "ratio": (cell["on_time"] / total) if total > 0 else None,
        }
    rows = sorted(rows_by_customer.values(), key=lambda r: r["customer_name"].lower())
    return {"weeks": list(weeks), "rows": rows}


@router.get("/sla", response_class=HTMLResponse)
async def sla_dashboard(
    request: Request,
    timeframe: str = Query("90"),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """On-time delivery summary + per-customer weekly heatmap.

    Cards and heatmap share one window and one definition (see
    ``sla_service``): the heatmap cells add up to the cards.
    """
    days = _SLA_TIMEFRAMES.get(timeframe, 90)
    timeframe_value = timeframe if timeframe in _SLA_TIMEFRAMES else "90"

    # Promised / delivered dates are tenant-local days; so is "today".
    tz = request_tz(request)
    today = local_today(tz)
    date_from = today - timedelta(days=days)

    summary = await sla_service.on_time_rate(
        db, date_from=date_from, date_to=today, today=today, tz=tz
    )
    cells = await sla_service.heatmap_data(db, date_from=date_from, today=today, tz=tz)
    grid = _heatmap_grid(cells, sla_service.heatmap_weeks(date_from, today))

    html = _templates(request).render(
        request,
        "admin/sla.html",
        {
            "principal": principal,
            "tenant": _tenant(request),
            "summary": summary,
            "grid": grid,
            "timeframe": timeframe_value,
            "timeframes": list(_SLA_TIMEFRAMES.keys()),
            "date_from": date_from,
            "date_to": today,
        },
    )
    return HTMLResponse(html)


# Re-export InvalidInvitation so other modules can pretend this router
# owns the staff invite flow even though the service layer does the work.
__all__ = ["InvalidInvitation", "router"]
