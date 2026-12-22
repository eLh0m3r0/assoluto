"""Accounting exports: orders → POHODA / Money S3 XML (tenant admins only).

GET routes:

* ``/app/admin/exports`` — small options page (statuses, period,
  customer, VAT, the tenant's own IČO). VAT defaults to the tenant's
  setting (:mod:`app.services.vat_settings`).
* ``/app/admin/exports/pohoda.xml`` — POHODA download. Also linked from
  the staff order list with the list's current filters, so "what I see
  is what I export".
* ``/app/admin/exports/money-s3.xml`` — the same selection for Money S3.

All are read-only GETs, so CSRF (POST-only double-submit) does not
apply; the router still carries ``verify_csrf`` like every other router.
Tenant isolation comes from the RLS-scoped session in ``get_db``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.deps import Principal, get_db, require_tenant_staff
from app.i18n import t as _t
from app.models.enums import STATUS_LABELS, OrderStatus, UserRole
from app.models.user import User
from app.routers.orders import queue_labels
from app.security.csrf import verify_csrf
from app.services.accounting_export import (
    DEFAULT_STATUSES,
    MAX_EXPORT_ORDERS,
    MONEY_S3_MEDIA_TYPE,
    POHODA_MEDIA_TYPE,
    ExportFilters,
    NothingToExport,
    TooManyOrders,
    build_money_s3_xml,
    build_pohoda_datapack,
    load_orders_for_export,
    parse_statuses,
)
from app.services.customer_service import list_customers, with_filtered_customer
from app.services.order_service import (
    DEFAULT_STALE_QUOTE_DAYS,
    UNASSIGNED,
    WORK_QUEUES,
    ActorRef,
)
from app.services.vat_settings import (
    PRICE_BASES,
    VAT_RATES,
    tenant_price_basis,
    tenant_vat_rate,
)
from app.timezones import request_tz

router = APIRouter(
    prefix="/app/admin/exports", tags=["exports"], dependencies=[Depends(verify_csrf)]
)

EXPORTS_PAGE = "/app/admin/exports"

# Query params the options page round-trips (and the error redirect
# preserves so the form comes back pre-filled).
_FORWARDED_PARAMS = (
    "status",
    "customer",
    "from",
    "to",
    "q",
    "assigned",
    "queue",
    "vat_rate",
    "price_basis",
    "ico",
)


def _require_tenant_admin(principal: Principal) -> None:
    """Exports hand out the whole order book — admin only.

    ``require_tenant_staff`` has already turned contacts away with 403.
    """
    if principal.role != UserRole.TENANT_ADMIN.value:
        raise HTTPException(status_code=403, detail="Tenant admin required")


def _tenant(request: Request):
    tenant = getattr(request.state, "tenant", None)
    if tenant is None:
        raise HTTPException(status_code=500, detail="Tenant not resolved")
    return tenant


def _parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


def _parse_uuid(raw: str | None) -> UUID | None:
    if not raw:
        return None
    try:
        return UUID(raw)
    except ValueError:
        return None


def _parse_assigned(raw: str | None, principal: Principal) -> UUID | str | None:
    # Same semantics as the order list's ``assigned`` filter.
    if not raw:
        return None
    if raw == "me":
        return principal.id
    if raw == UNASSIGNED:
        return UNASSIGNED
    return _parse_uuid(raw)


def _tenant_ico(tenant) -> str:
    """The tenant's own IČO, if billing details were filled in."""
    blob = getattr(tenant, "settings", None) or {}
    return str(blob.get("billing_ico") or "").strip()


def _stale_quote_days(request: Request) -> int:
    """Same setting the order list uses for the "stale quotes" queue."""
    settings = getattr(request.app.state, "settings", None)
    return int(getattr(settings, "quote_reminder_days", 0) or DEFAULT_STALE_QUOTE_DAYS)


def _filters_from_request(request: Request, principal: Principal) -> ExportFilters:
    params = request.query_params
    return ExportFilters(
        statuses=parse_statuses(params.getlist("status")),
        customer_id=_parse_uuid(params.get("customer")),
        date_from=_parse_date(params.get("from")),
        date_to=_parse_date(params.get("to")),
        q=(params.get("q") or "").strip() or None,
        assigned_to=_parse_assigned(params.get("assigned"), principal),
        queue=params.get("queue") if params.get("queue") in WORK_QUEUES else None,
        stale_quote_days=_stale_quote_days(request),
    )


def _back_to_page(request: Request, error: str) -> RedirectResponse:
    kept = [(k, v) for k, v in request.query_params.multi_items() if k in _FORWARDED_PARAMS]
    kept.append(("error", error))
    return RedirectResponse(url=f"{EXPORTS_PAGE}?{urlencode(kept)}", status_code=303)


def _page_url_without(request: Request, key: str) -> str:
    """This page with one filter dropped (the "Remove" links)."""
    kept = [
        (k, v) for k, v in request.query_params.multi_items() if k in _FORWARDED_PARAMS and k != key
    ]
    return f"{EXPORTS_PAGE}?{urlencode(kept)}" if kept else EXPORTS_PAGE


async def _carried_filters(
    request: Request, db: AsyncSession, principal: Principal
) -> list[dict[str, str]]:
    """Filters taken over from the order list that have no field here.

    They travel as hidden inputs, so the page has to name them: exporting
    a period "for the accountant" with a forgotten work queue handed over
    an incomplete file without a word (F-BE-006).
    """
    params = request.query_params
    shown: list[dict[str, str]] = []

    def add(key: str, label: str, value: str) -> None:
        shown.append(
            {"key": key, "label": label, "value": value, "url": _page_url_without(request, key)}
        )

    queue = params.get("queue")
    if queue in WORK_QUEUES:
        add("queue", _t(request, "Work queue"), queue_labels(request)[str(queue)])
    search = (params.get("q") or "").strip()
    if search:
        add("q", _t(request, "Search"), search)
    assigned = _parse_assigned(params.get("assigned"), principal)
    if assigned is not None:
        if assigned == UNASSIGNED:
            who = _t(request, "Unassigned")
        elif assigned == principal.id:
            who = _t(request, "Assigned to me")
        else:
            name = await db.scalar(select(User.full_name).where(User.id == assigned))
            who = name or "—"
        add("assigned", _t(request, "Responsible"), who)
    return shown


@router.get("", response_class=HTMLResponse)
async def exports_page(
    request: Request,
    error: str | None = None,
    notice: str | None = None,
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    _require_tenant_admin(principal)
    tenant = _tenant(request)
    params = request.query_params
    raw_statuses = params.getlist("status")
    selected = parse_statuses(raw_statuses)
    saved_vat_rate = tenant_vat_rate(tenant)
    # "" = nobody has said yet; the page asks instead of assuming (F-BIZ-004).
    vat_rate = params.get("vat_rate") or ""
    price_basis = params.get("price_basis") or ""
    customers = await with_filtered_customer(
        db, await list_customers(db), _parse_uuid(params.get("customer"))
    )
    html = request.app.state.templates.render(
        request,
        "admin/exports.html",
        {
            "principal": principal,
            "tenant": tenant,
            "error": error,
            "notice": notice,
            "customers": customers,
            "carried_filters": await _carried_filters(request, db, principal),
            "status_options": [(s.value, STATUS_LABELS[s]) for s in OrderStatus],
            "selected_statuses": {s.value for s in selected},
            "default_statuses": {s.value for s in DEFAULT_STATUSES},
            "filters": {
                "customer": params.get("customer") or "",
                "from": params.get("from") or "",
                "to": params.get("to") or "",
                "q": params.get("q") or "",
                "assigned": params.get("assigned") or "",
                "queue": params.get("queue") if params.get("queue") in WORK_QUEUES else "",
            },
            "vat_rate": vat_rate if vat_rate in VAT_RATES else (saved_vat_rate or ""),
            "vat_setting_missing": saved_vat_rate is None,
            "price_basis": (
                price_basis if price_basis in PRICE_BASES else tenant_price_basis(tenant)
            ),
            "ico": params.get("ico", _tenant_ico(tenant)),
            "max_orders": MAX_EXPORT_ORDERS,
        },
    )
    return HTMLResponse(html)


async def _export(
    request: Request,
    *,
    target: str,
    vat_rate: str | None,
    price_basis: str | None,
    ico: str | None,
    principal: Principal,
    db: AsyncSession,
) -> Response:
    """Shared body of the POHODA / Money S3 downloads."""
    _require_tenant_admin(principal)
    tenant = _tenant(request)

    # Not given (the one-click button) = the tenant's setting. Never chosen
    # = ask: a file without VAT is wrong for most shops, line by line.
    vat_rate = vat_rate or tenant_vat_rate(tenant)
    if vat_rate is None:
        return _back_to_page(
            request, _t(request, "Choose the VAT rate first, so that the file has the right VAT.")
        )
    # Chosen on the export page = for the whole file. The one-click button
    # sends nothing; then each order keeps the basis it was agreed under.
    chosen_for_file = bool(price_basis)
    price_basis = price_basis or tenant_price_basis(tenant)
    if vat_rate not in VAT_RATES or price_basis not in PRICE_BASES:
        return _back_to_page(request, _t(request, "Unknown VAT rate."))
    prices_include_vat = price_basis == "gross"

    filters = _filters_from_request(request, principal)
    actor = ActorRef(type=principal.type, id=principal.id, customer_id=principal.customer_id)
    try:
        orders = await load_orders_for_export(
            db, actor=actor, filters=filters, tz=request_tz(request)
        )
    except TooManyOrders:
        return _back_to_page(
            request,
            _t(request, "Too many orders for one file. Narrow the period and export in parts."),
        )
    if not orders:
        message = _t(request, "No orders match the selected filters.")
        if set(filters.statuses) == set(DEFAULT_STATUSES):
            # The list the user came from may well show orders (F-UX-008).
            message += " " + _t(request, "Only confirmed and later orders are exported.")
        return _back_to_page(request, message)

    if chosen_for_file:
        orders = [replace(o, prices_include_vat=None) for o in orders]

    # Local wall-clock time for the file name and the import note.
    now = datetime.now(request_tz(request))
    # ``ico`` absent → tenant's billing IČO; present but blank → omit on
    # purpose (the program then imports into the open accounting unit).
    target_ico = (_tenant_ico(tenant) if ico is None else ico.strip()) or None
    label = f"Assoluto {tenant.slug} {now:%Y-%m-%d %H:%M}"
    try:
        if target == "money":
            body = build_money_s3_xml(
                orders,
                ico=target_ico,
                vat_rate=vat_rate,
                prices_include_vat=prices_include_vat,
                description=label,
            )
            media_type = MONEY_S3_MEDIA_TYPE
            filename = f"money-s3-objednavky-{now:%Y%m%d}.xml"
        else:
            body = build_pohoda_datapack(
                orders,
                pack_id=f"assoluto-{tenant.slug}-{now:%Y%m%d%H%M%S}",
                ico=target_ico,
                vat_rate=vat_rate,
                prices_include_vat=prices_include_vat,
                note=label,
            )
            media_type = POHODA_MEDIA_TYPE
            filename = f"pohoda-objednavky-{now:%Y%m%d}.xml"
    except NothingToExport:  # pragma: no cover - guarded above
        return _back_to_page(request, _t(request, "No orders match the selected filters."))

    return Response(
        content=body,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/pohoda.xml")
async def export_pohoda_xml(
    request: Request,
    vat_rate: str | None = Query(None),
    price_basis: str | None = Query(None),
    ico: str | None = Query(None),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Download matching orders as a POHODA ``dataPack`` (received orders)."""
    return await _export(
        request,
        target="pohoda",
        vat_rate=vat_rate,
        price_basis=price_basis,
        ico=ico,
        principal=principal,
        db=db,
    )


@router.get("/money-s3.xml")
async def export_money_s3_xml(
    request: Request,
    vat_rate: str | None = Query(None),
    price_basis: str | None = Query(None),
    ico: str | None = Query(None),
    principal: Principal = Depends(require_tenant_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Download matching orders as Money S3 ``SeznamObjPrij`` (received orders)."""
    return await _export(
        request,
        target="money",
        vat_rate=vat_rate,
        price_basis=price_basis,
        ico=ico,
        principal=principal,
        db=db,
    )
