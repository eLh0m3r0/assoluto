"""Tenant staff routes for managing customers and their contacts."""

from __future__ import annotations

from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.deps import Principal, get_db, require_tenant_staff
from app.i18n import t as _t
from app.models.customer import CustomerContact
from app.models.enums import CustomerContactRole
from app.models.tenant import Tenant
from app.security.csrf import verify_csrf
from app.security.email_throttle import tenant_may_invite
from app.security.rate_limit import limit as rate_limit
from app.services.audit_service import actor_from_principal
from app.services.auth_service import (
    InvalidInvitation,
    InvalidInviteAddress,
    create_invitation_token,
    invite_customer_contact,
)
from app.services.customer_service import (
    create_customer,
    get_customer,
    list_archived_customers,
    list_contacts_for_customer,
    list_recent_orders_for_customer,
    set_customer_archived,
    update_customer,
)
from app.services.locale_service import resolve_email_locale
from app.services.reply_address import configured_reply_to
from app.tasks.email_tasks import send_invitation
from app.urls import powered_by_url

router = APIRouter(prefix="/app", tags=["customers"], dependencies=[Depends(verify_csrf)])


def _templates(request: Request):
    return request.app.state.templates


def _tenant(principal: Principal, request: Request) -> Tenant:
    tenant = getattr(request.state, "tenant", None)
    if tenant is None:
        raise HTTPException(status_code=500, detail="Tenant not resolved")
    return tenant


def _parse_contact_role(raw: str) -> CustomerContactRole:
    """Form value -> role; anything unknown falls back to a plain user."""
    try:
        return CustomerContactRole((raw or "").strip())
    except ValueError:
        return CustomerContactRole.CUSTOMER_USER


async def _detail_context(
    db: AsyncSession,
    request: Request,
    principal: Principal,
    customer,
    *,
    error: str | None = None,
    notice: str | None = None,
) -> dict:
    """Everything ``customers/detail.html`` needs, on every render path."""
    contacts = await list_contacts_for_customer(db, customer.id)
    orders, orders_total = await list_recent_orders_for_customer(db, customer.id, limit=10)
    return {
        "principal": principal,
        "tenant": _tenant(principal, request),
        "customer": customer,
        "contacts": contacts,
        "orders": orders,
        "orders_total": orders_total,
        "contact_roles": [r.value for r in CustomerContactRole],
        "error": error,
        "notice": notice,
    }


def schedule_contact_invitation(
    request: Request,
    background_tasks: BackgroundTasks,
    settings: Settings,
    *,
    tenant: Tenant,
    customer,
    contact: CustomerContact,
) -> None:
    """Sign an invitation token and queue the invitation email.

    The caller MUST have committed the contact row first (CLAUDE.md §2).
    Shared by the staff invite form and the customer-admin team page.
    """
    from app.urls import tenant_base_url

    token = create_invitation_token(
        settings.app_secret_key,
        tenant_id=tenant.id,
        contact_id=contact.id,
    )
    invite_url = f"{tenant_base_url(settings, tenant)}/invite/accept?token={token}"
    locale = resolve_email_locale(
        recipient=contact, customer=customer, tenant=tenant, settings=settings
    )
    background_tasks.add_task(
        send_invitation,
        request.app.state.email_sender,
        to=contact.email,
        tenant_name=tenant.name,
        customer_name=customer.name,
        contact_name=contact.full_name,
        invite_url=invite_url,
        locale=locale,
        powered_by_url=powered_by_url(settings, tenant),
        reply_to=configured_reply_to(tenant),
    )


@router.get("/customers", response_class=HTMLResponse)
async def customers_index(
    request: Request,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    from app.services.customer_service import list_customers_with_stats

    stats = await list_customers_with_stats(db)
    archived = await list_archived_customers(db)
    html = _templates(request).render(
        request,
        "customers/list.html",
        {
            "principal": principal,
            "tenant": _tenant(principal, request),
            "stats": stats,
            "archived": archived,
        },
    )
    return HTMLResponse(html)


@router.get("/customers/new", response_class=HTMLResponse)
async def customers_new_form(
    request: Request,
    principal: Principal = Depends(require_tenant_staff),
) -> HTMLResponse:
    html = _templates(request).render(
        request,
        "customers/form.html",
        {
            "principal": principal,
            "tenant": _tenant(principal, request),
            "form": {},
            "error": None,
            "notice": None,
        },
    )
    return HTMLResponse(html)


@router.post("/customers", response_class=HTMLResponse)
async def customers_create(
    request: Request,
    name: str = Form(...),
    ico: str = Form(""),
    dic: str = Form(""),
    notes: str = Form(""),
    can_add_items: str = Form("on"),
    can_use_catalog: str = Form(""),
    can_set_prices: str = Form(""),
    can_upload_files: str = Form("on"),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    order_perms = {
        "can_add_items": can_add_items == "on",
        "can_use_catalog": can_use_catalog == "on",
        "can_set_prices": can_set_prices == "on",
        "can_upload_files": can_upload_files == "on",
    }
    try:
        customer = await create_customer(
            db,
            tenant_id=principal.tenant_id,
            name=name,
            ico=ico,
            dic=dic,
            notes=notes,
            order_permissions=order_perms,
            audit_actor=actor_from_principal(principal),
        )
    except ValueError as exc:
        html = _templates(request).render(
            request,
            "customers/form.html",
            {
                "principal": principal,
                "tenant": _tenant(principal, request),
                "form": {"name": name, "ico": ico, "dic": dic, "notes": notes},
                "error": str(exc),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    notice = quote(_t(request, "Customer created."))
    return RedirectResponse(url=f"/app/customers/{customer.id}?notice={notice}", status_code=303)


@router.get("/customers/{customer_id}", response_class=HTMLResponse)
async def customers_detail(
    customer_id: UUID,
    request: Request,
    notice: str | None = None,
    error: str | None = None,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    customer = await get_customer(db, customer_id)
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")

    html = _templates(request).render(
        request,
        "customers/detail.html",
        await _detail_context(db, request, principal, customer, error=error, notice=notice),
    )
    return HTMLResponse(html)


@router.get("/customers/{customer_id}/edit", response_class=HTMLResponse)
async def customers_edit_form(
    customer_id: UUID,
    request: Request,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    customer = await get_customer(db, customer_id)
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    perms = customer.order_permissions or {}
    html = _templates(request).render(
        request,
        "customers/form.html",
        {
            "principal": principal,
            "tenant": _tenant(principal, request),
            "customer": customer,
            "form": {
                "name": customer.name,
                "ico": customer.ico or "",
                "dic": customer.dic or "",
                "notes": customer.notes or "",
                # Defaults MUST match OrderPermissions.from_dict, which
                # treats every missing key as True. Rendering
                # can_set_prices with a False default showed an unticked
                # box for the `{}` permissions that migration 0008 gave
                # every pre-existing customer — so staff read "these
                # contacts cannot price line items" off a lock that was
                # not actually engaged.
                "can_add_items": "on" if perms.get("can_add_items", True) else "",
                "can_use_catalog": "on" if perms.get("can_use_catalog", True) else "",
                "can_set_prices": "on" if perms.get("can_set_prices", True) else "",
                "can_upload_files": "on" if perms.get("can_upload_files", True) else "",
                "preferred_locale": customer.preferred_locale or "",
                "weekly_summary_enabled": "on" if customer.weekly_summary_enabled else "",
            },
            "error": None,
            "notice": None,
        },
    )
    return HTMLResponse(html)


@router.post("/customers/{customer_id}", response_class=HTMLResponse)
async def customers_update(
    customer_id: UUID,
    request: Request,
    name: str = Form(...),
    ico: str = Form(""),
    dic: str = Form(""),
    notes: str = Form(""),
    can_add_items: str = Form(""),
    can_use_catalog: str = Form(""),
    can_set_prices: str = Form(""),
    can_upload_files: str = Form(""),
    preferred_locale: str = Form(""),
    weekly_summary_enabled: str = Form(""),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    customer = await get_customer(db, customer_id)
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    order_perms = {
        "can_add_items": can_add_items == "on",
        "can_use_catalog": can_use_catalog == "on",
        "can_set_prices": can_set_prices == "on",
        "can_upload_files": can_upload_files == "on",
    }
    from app.i18n import supported_locale_list

    supported = supported_locale_list(settings.supported_locales)
    loc = (preferred_locale or "").strip().lower().split("-", 1)[0]
    clean_locale = loc if loc and loc in supported else None
    try:
        await update_customer(
            db,
            customer,
            name=name,
            ico=ico,
            dic=dic,
            notes=notes,
            order_permissions=order_perms,
            preferred_locale=clean_locale,
            weekly_summary_enabled=weekly_summary_enabled == "on",
            audit_actor=actor_from_principal(principal),
        )
    except ValueError as exc:
        html = _templates(request).render(
            request,
            "customers/form.html",
            {
                "principal": principal,
                "tenant": _tenant(principal, request),
                "customer": customer,
                "form": {
                    "name": name,
                    "ico": ico,
                    "dic": dic,
                    "notes": notes,
                    "can_add_items": can_add_items,
                    "can_use_catalog": can_use_catalog,
                    "can_set_prices": can_set_prices,
                    "can_upload_files": can_upload_files,
                    "preferred_locale": preferred_locale,
                    "weekly_summary_enabled": weekly_summary_enabled,
                },
                "error": str(exc),
                "notice": None,
            },
        )
        return HTMLResponse(html, status_code=400)

    notice = quote(_t(request, "Changes saved."))
    return RedirectResponse(url=f"/app/customers/{customer.id}?notice={notice}", status_code=303)


@router.post("/customers/{customer_id}/contacts", response_class=HTMLResponse)
@rate_limit("60/hour")
async def customers_invite_contact(
    customer_id: UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    email: str = Form(...),
    full_name: str = Form(...),
    role: str = Form(""),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    customer = await get_customer(db, customer_id)
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    if not customer.is_active:
        return RedirectResponse(
            url=f"/app/customers/{customer_id}?error="
            + quote(_t(request, "This client is archived. Unarchive it to invite contacts.")),
            status_code=303,
        )

    if not tenant_may_invite(
        principal.tenant_id, getattr(request.state, "subscription_status", None)
    ):
        from app.routers.tenant_admin import invite_cap_message

        return RedirectResponse(
            url=f"/app/customers/{customer_id}?error={quote(invite_cap_message(request))}",
            status_code=303,
        )

    try:
        # SAVEPOINT: a duplicate-email IntegrityError rolls back only the
        # INSERT, so the request transaction (and its RLS tenant context)
        # stays usable for re-rendering the page below.
        async with db.begin_nested():
            contact = await invite_customer_contact(
                db,
                tenant_id=principal.tenant_id,
                customer_id=customer_id,
                email=email,
                full_name=full_name,
                role=_parse_contact_role(role),
            )
    except (InvalidInvitation, IntegrityError) as exc:
        html = _templates(request).render(
            request,
            "customers/detail.html",
            await _detail_context(
                db,
                request,
                principal,
                customer,
                error=(
                    _t(request, "A contact with the same email already exists.")
                    if isinstance(exc, IntegrityError)
                    else _t(request, "Email address is not valid.")
                    if isinstance(exc, InvalidInviteAddress)
                    else str(exc)
                ),
            ),
        )
        return HTMLResponse(html, status_code=400)

    # Generate signed token and enqueue the invitation email as a
    # background task so we don't block the request on SMTP I/O.
    # Explicit commit first — see CLAUDE.md "BackgroundTasks + explicit
    # commit" for why this is mandatory.
    await db.commit()
    schedule_contact_invitation(
        request,
        background_tasks,
        settings,
        tenant=_tenant(principal, request),
        customer=customer,
        contact=contact,
    )

    notice = quote(_t(request, "Invitation sent."))
    return RedirectResponse(url=f"/app/customers/{customer.id}?notice={notice}", status_code=303)


async def _get_contact(db: AsyncSession, *, customer_id: UUID, contact_id: UUID) -> CustomerContact:
    row = (
        await db.execute(
            select(CustomerContact).where(
                CustomerContact.id == contact_id,
                CustomerContact.customer_id == customer_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    return row


@router.post("/customers/{customer_id}/contacts/{contact_id}/edit", response_class=HTMLResponse)
async def customers_contact_edit(
    customer_id: UUID,
    contact_id: UUID,
    request: Request,
    full_name: str = Form(...),
    preferred_locale: str = Form(""),
    role: str = Form(""),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    contact = await _get_contact(db, customer_id=customer_id, contact_id=contact_id)
    cleaned = (full_name or "").strip()
    if not cleaned:
        return RedirectResponse(
            url=f"/app/customers/{customer_id}?error={quote(_t(request, 'Name cannot be empty.'))}",
            status_code=303,
        )
    from app.i18n import supported_locale_list

    supported = supported_locale_list(settings.supported_locales)
    loc = (preferred_locale or "").strip().lower().split("-", 1)[0]
    contact.preferred_locale = loc if loc and loc in supported else None
    contact.full_name = cleaned
    # Older forms without the role select leave the role untouched.
    if role:
        contact.role = _parse_contact_role(role)
    await db.flush()
    return RedirectResponse(
        url=f"/app/customers/{customer_id}?notice={quote(_t(request, 'Changes saved.'))}",
        status_code=303,
    )


@router.post("/customers/{customer_id}/contacts/{contact_id}/disable", response_class=HTMLResponse)
async def customers_contact_disable(
    customer_id: UUID,
    contact_id: UUID,
    request: Request,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    contact = await _get_contact(db, customer_id=customer_id, contact_id=contact_id)
    contact.is_active = False
    contact.session_version += 1
    await db.flush()
    return RedirectResponse(
        url=f"/app/customers/{customer_id}?notice={quote(_t(request, 'Contact disabled.'))}",
        status_code=303,
    )


@router.post(
    "/customers/{customer_id}/contacts/{contact_id}/reactivate", response_class=HTMLResponse
)
async def customers_contact_reactivate(
    customer_id: UUID,
    contact_id: UUID,
    request: Request,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    contact = await _get_contact(db, customer_id=customer_id, contact_id=contact_id)
    if not contact.is_active:
        from app.routers.tenant_admin import _reactivation_refusal

        refusal = await _reactivation_refusal(
            request, db, row=contact, tenant_id=principal.tenant_id, metric="contacts"
        )
        if refusal is not None:
            return RedirectResponse(
                url=f"/app/customers/{customer_id}?error={quote(refusal)}", status_code=303
            )
    contact.is_active = True
    await db.flush()
    return RedirectResponse(
        url=f"/app/customers/{customer_id}?notice={quote(_t(request, 'Contact reactivated.'))}",
        status_code=303,
    )


@router.post(
    "/customers/{customer_id}/contacts/{contact_id}/resend-invite", response_class=HTMLResponse
)
async def customers_contact_resend_invite(
    customer_id: UUID,
    contact_id: UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    contact = await _get_contact(db, customer_id=customer_id, contact_id=contact_id)
    customer = await get_customer(db, customer_id)
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    if contact.password_hash:
        return RedirectResponse(
            url=(
                f"/app/customers/{customer_id}?error="
                + quote(
                    _t(
                        request,
                        "This contact already has a password; use a password reset instead.",
                    )
                )
            ),
            status_code=303,
        )

    from app.security.email_throttle import INVITE_RESEND_THROTTLE

    if not INVITE_RESEND_THROTTLE.allow(contact.email) or not tenant_may_invite(
        principal.tenant_id, getattr(request.state, "subscription_status", None)
    ):
        return RedirectResponse(
            url=(
                f"/app/customers/{customer_id}?error="
                + quote(
                    _t(
                        request,
                        "Too many invitations sent recently. Try again later.",
                    )
                )
            ),
            status_code=303,
        )

    # Restart the 14-day purge clock (audit LOGIC-10): the stale-invite
    # job keys on invited_at, so without this a link re-sent on day 13
    # was deleted together with the contact two days later.
    from datetime import UTC, datetime

    contact.invited_at = datetime.now(UTC)
    await db.commit()

    schedule_contact_invitation(
        request,
        background_tasks,
        settings,
        tenant=_tenant(principal, request),
        customer=customer,
        contact=contact,
    )
    return RedirectResponse(
        url=f"/app/customers/{customer_id}?notice={quote(_t(request, 'Invitation resent.'))}",
        status_code=303,
    )


# ------------------------------------------------------- archive / block


@router.post("/customers/{customer_id}/archive", response_class=HTMLResponse)
async def customers_archive(
    customer_id: UUID,
    request: Request,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Archive / block a client: contacts are locked out, data is kept (LOGIC-15)."""
    customer = await get_customer(db, customer_id)
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    await set_customer_archived(
        db, customer, archived=True, audit_actor=actor_from_principal(principal)
    )
    notice = quote(_t(request, "Client archived. Its contacts can no longer sign in."))
    return RedirectResponse(url=f"/app/customers/{customer_id}?notice={notice}", status_code=303)


@router.post("/customers/{customer_id}/unarchive", response_class=HTMLResponse)
async def customers_unarchive(
    customer_id: UUID,
    request: Request,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    customer = await get_customer(db, customer_id)
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    await set_customer_archived(
        db, customer, archived=False, audit_actor=actor_from_principal(principal)
    )
    notice = quote(_t(request, "Client restored. Its contacts can sign in again."))
    return RedirectResponse(url=f"/app/customers/{customer_id}?notice={notice}", status_code=303)
