"""Tenant VAT setting used by the accounting exports (F-BIZ-004).

The portal does no VAT arithmetic. It only has to tell the accounting
program whether the supplier charges VAT and whether the prices typed
into orders already contain it, otherwise the import is wrong for every
order. Both live in ``tenants.settings`` (no migration) and are edited on
``/app/admin/tenant-settings``.

"Never chosen" is a state of its own: :func:`tenant_vat_rate` returns
``None`` and the exports ask instead of assuming a non-payer.
"""

from __future__ import annotations

from typing import Any

from app.i18n import get_translations

#: Keys inside ``tenants.settings``.
VAT_RATE_KEY = "vat_rate"
PRICE_BASIS_KEY = "price_basis"

#: Not a payer / standard rate / reduced rate (POHODA's own codes).
VAT_RATES: tuple[str, ...] = ("none", "high", "low")

#: Prices in orders are without VAT / already include it.
PRICE_BASES: tuple[str, ...] = ("net", "gross")
DEFAULT_PRICE_BASIS = "net"


def _setting(tenant: Any, key: str) -> Any:
    blob = getattr(tenant, "settings", None) if tenant is not None else None
    return blob.get(key) if isinstance(blob, dict) else None


def tenant_vat_rate(tenant: Any) -> str | None:
    """The chosen rate code, or ``None`` when the tenant never chose."""
    value = _setting(tenant, VAT_RATE_KEY)
    return value if value in VAT_RATES else None


def tenant_price_basis(tenant: Any) -> str:
    value = _setting(tenant, PRICE_BASIS_KEY)
    return value if value in PRICE_BASES else DEFAULT_PRICE_BASIS


def suggested_price_note(vat_rate: str, price_basis: str, locale: str) -> str:
    """The price note matching the setting, in ``locale`` (customers read it)."""
    # Bound to the name ``gettext`` so the extract keyword picks the
    # msgids up (CLAUDE.md §7).
    gettext = get_translations(locale).gettext
    if vat_rate == "none":
        return gettext("We are not a VAT payer.")
    if price_basis == "gross":
        return gettext("Prices include VAT.")
    return gettext("Prices are exclusive of VAT.")
