"""Jinja2 template setup.

We use `jinja2-fragments` so that HTMX endpoints can return a named fragment
from a full template without duplicating markup. Non-HTMX requests get the
full page; HTMX requests get only the requested block.

### Thread safety note

``jinja2.ext.i18n.install_gettext_translations`` is a **mutating** call on
the ``Environment``. Calling it per-request on a shared Environment — as
an earlier draft of this module did — races under concurrent requests and
can leak e.g. Czech translations into a render started for an English
client. To fix that we keep a **per-locale cache** of fully-configured
``Environment`` instances. Each instance has ``install_gettext_translations``
called exactly once at construction time and is never mutated after.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from babel import Locale, UnknownLocaleError
from babel.numbers import format_decimal, format_percent
from babel.units import format_unit
from fastapi import Request
from jinja2 import Environment, FileSystemLoader, pass_context, select_autoescape
from jinja2_fragments import render_block
from markupsafe import Markup

from app import __version__
from app.config import Settings
from app.i18n import get_translations, identity_translations
from app.services.early_access import early_access_info
from app.services.price_note import price_note_digest
from app.timezones import format_local, request_tz, to_local

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


_CURRENCY_SYMBOLS = {
    "CZK": "Kč",
    "EUR": "€",
    "USD": "$",
}


def _money_filter(cents: Any, currency: str = "CZK") -> str:
    """Render a minor-unit amount as a human-friendly price.

    Examples:
        money_filter(49000, "CZK")  -> "490 Kč"
        money_filter(49050, "CZK")  -> "490,50 Kč"
        money_filter(1990, "EUR")   -> "19,90 €"
        money_filter(None, "CZK")   -> "—"

    Czech-style formatting: comma decimal separator, space thousands
    separator, currency symbol after the amount with a single space.
    Non-mapped currencies fall back to the ISO code.
    """
    if cents is None:
        return "—"
    try:
        amount_minor = int(cents)
    except (TypeError, ValueError, OverflowError, ArithmeticError):
        # OverflowError: int(Decimal("Infinity")); ValueError: NaN.
        return "—"
    code = (currency or "CZK").upper()
    symbol = _CURRENCY_SYMBOLS.get(code, code)
    whole, fraction = divmod(abs(amount_minor), 100)
    # Czech thousands separator is a regular space (U+0020 is fine in HTML).
    whole_str = f"{whole:,}".replace(",", " ")
    sign = "-" if amount_minor < 0 else ""
    value = f"{sign}{whole_str},{fraction:02d}" if fraction else f"{sign}{whole_str}"
    return f"{value} {symbol}"


def _money_major_filter(value: Any, currency: str = "CZK") -> str:
    """Render a major-unit Decimal amount with Czech formatting.

    Use this for values stored in the major unit (e.g. ``order.quoted_total``
    — Decimal("2050.00") meaning 2050 CZK). The ``money`` filter
    operates on cents and is wrong for these columns.

    Examples:
        money_major("2050.00", "CZK") -> "2 050 Kč"
        money_major("2050.50", "CZK") -> "2 050,50 Kč"
        money_major(None, "CZK")      -> "—"
    """
    if value is None:
        return "—"
    try:
        amount = Decimal(value)
    except (TypeError, ValueError, ArithmeticError):
        return "—"
    # ``NaN`` / ``Infinity`` must never take a page down (audit
    # 2026-10-03 LOGIC-1: one poisoned line 500'd the whole order list).
    if not amount.is_finite():
        return "—"
    code = (currency or "CZK").upper()
    symbol = _CURRENCY_SYMBOLS.get(code, code)
    # Quantise to 2 decimals, half-up like the line totals.
    try:
        q = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except ArithmeticError:
        return "—"
    whole_int = int(q)
    # Fraction as integer cents.
    frac = abs(int((q - whole_int) * 100))
    whole_str = f"{abs(whole_int):,}".replace(",", " ")
    sign = "-" if q < 0 else ""
    value_str = f"{sign}{whole_str},{frac:02d}" if frac else f"{sign}{whole_str}"
    return f"{value_str} {symbol}"


def _babel_locale(locale: str | None) -> Locale:
    """Babel ``Locale`` for number / plural rules; English when unknown."""
    try:
        return Locale.parse((locale or "en").replace("-", "_"))
    except (UnknownLocaleError, ValueError, TypeError):
        return Locale.parse("en")


def _plural_pick(forms: str | dict[str, str], n: int, loc: Locale) -> str:
    """Pick the CLDR plural form of ``forms`` for ``n`` (``other`` fallback)."""
    if isinstance(forms, str):
        return forms
    return forms.get(loc.plural_form(n), forms["other"])


def _to_decimal(value: Any) -> Decimal | None:
    """``Decimal`` for a finite number (or numeric string), else ``None``."""
    if value is None or isinstance(value, bool):
        return None
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (TypeError, ValueError, ArithmeticError):
        return None
    return dec if dec.is_finite() else None


def _qty_filter_for_locale(locale: str) -> Any:
    """Quantity for display, in the page's number format (demo review P2-2).

    No trailing zeros, the locale's decimal and grouping separators::

        cs: Decimal('24.500') -> '24,5'    Decimal('1200') -> '1 200' (NBSP)
        de: '24,5'                         '1.200'
        en: '24.5'                         '1,200'

    For ``<input type="number" value=…>`` use ``qty_input`` instead — a
    browser drops a value with a decimal comma or a group separator.
    """
    loc = _babel_locale(locale)

    def _filter(value: Any) -> str:
        if value is None:
            return ""
        dec = _to_decimal(value)
        if dec is None:
            return str(value)
        # Quantities are NUMERIC(12, 3): three decimals never round anything.
        return format_decimal(dec, format="#,##0.###", locale=loc)

    return _filter


def _filesize_filter_for_locale(locale: str) -> Any:
    """A byte count as a short, localised size (demo review N7)::

        cs: 46490 -> '45,4 kB'   de: '45,4 kB'   en: '45.4 kB'

    Binary steps (1 kB = 1024 B), like the size the page showed before,
    one decimal at most. ``None`` / non-numeric input renders as ``''``.
    """
    loc = _babel_locale(locale)

    def _filter(value: Any) -> str:
        size = _to_decimal(value)
        if size is None or size < 0:
            return ""
        if size < 1024:
            unit, amount = "digital-byte", size
        elif size < 1024 * 1024:
            unit, amount = "digital-kilobyte", size / 1024
        else:
            unit, amount = "digital-megabyte", size / (1024 * 1024)
        amount = amount.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        return format_unit(amount, unit, length="short", format="#,##0.#", locale=loc)

    return _filter


def _percent_filter_for_locale(locale: str) -> Any:
    """A ratio in ``[0, 1]`` as a localised percentage (demo review P2-2).

    ``decimals`` is the *maximum* number of decimals; trailing zeros go::

        cs: 1.0 -> '100 %'   0.953 -> '95,3 %'   (NBSP before %)
        de: '100 %'          '95,3 %'
        en: '100%'           '95.3%'

    ``None`` / non-numeric input renders as an en dash.
    """
    loc = _babel_locale(locale)

    def _filter(value: Any, decimals: int = 1) -> str:
        ratio = _to_decimal(value)
        if ratio is None:
            return "\u2013"
        step = Decimal(1).scaleb(-max(0, int(decimals)))
        pct = (ratio * 100).quantize(step, rounding=ROUND_HALF_UP).normalize()
        return format_percent(pct / 100, locale=loc, decimal_quantization=False)

    return _filter


# Locale-aware timeago strings. The filter chooses the right map based on
# the Environment locale (set when the per-locale Environment is built).
# Czech form is short to keep the dashboard activity widget compact; the
# leading "před " is dropped because the unit suffixes are unambiguous.
#
# A value is either one string or a dict keyed by CLDR plural category
# (``one`` / ``few`` / ``many`` / ``other``) — see :func:`_plural_pick`.
_TIMEAGO_STRINGS: dict[str, dict[str, str | dict[str, str]]] = {
    "en": {
        "just_now": "just now",
        "min": "{n}m ago",
        "hour": "{n}h ago",
        "day": "{n}d ago",
        "week": "{n}w ago",
        "month": "{n}mo ago",
        "year": "{n}y ago",
    },
    "cs": {
        "just_now": "právě teď",
        "min": "před {n} min",
        "hour": "před {n} h",
        # Czech instrumental: "před 1 dnem", "před 2 dny", "před 5 dny".
        "day": {"one": "před {n} dnem", "other": "před {n} dny"},
        "week": "před {n} týd.",
        "month": "před {n} měs.",
        "year": "před {n} r.",
    },
    "de": {
        "just_now": "gerade eben",
        "min": "vor {n} Min.",
        "hour": "vor {n} Std.",
        "day": "vor {n} Tg.",
        "week": "vor {n} Wo.",
        "month": "vor {n} Mon.",
        "year": "vor {n} J.",
    },
}


def _timeago_filter_for_locale(locale: str) -> Any:
    """Return a Jinja filter that renders a datetime as a short relative-
    time string in ``locale``. Unknown locales fall back to English.

    Examples (CS):
        právě teď    (< 60 s)
        před 5 min   (< 1 h)
        před 2 h     (< 24 h)
        před 1 dnem  (1 d — Czech plural via CLDR rules)
        před 3 dny   (< 14 d)
        před 2 týd.  (< 60 d)
        před 4 měs.  (< 365 d)
        před 2 r.    (else)
    """
    strings = _TIMEAGO_STRINGS.get(locale, _TIMEAGO_STRINGS["en"])
    loc = _babel_locale(locale if locale in _TIMEAGO_STRINGS else "en")

    def _fmt(key: str, n: int) -> str:
        return _plural_pick(strings[key], n, loc).format(n=n)

    def _filter(value: Any) -> str:
        if value is None:
            return "—"
        if not isinstance(value, datetime):
            return str(value)
        # Naive datetimes are treated as UTC (everything we persist is TIMESTAMPTZ).
        moment = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        delta = datetime.now(UTC) - moment
        seconds = int(delta.total_seconds())
        if seconds < 0:
            seconds = 0
        if seconds < 60:
            return _fmt("just_now", 0)
        minutes = seconds // 60
        if minutes < 60:
            return _fmt("min", minutes)
        hours = minutes // 60
        if hours < 24:
            return _fmt("hour", hours)
        days = hours // 24
        if days < 14:
            return _fmt("day", days)
        if days < 60:
            return _fmt("week", days // 7)
        if days < 365:
            return _fmt("month", days // 30)
        return _fmt("year", days // 365)

    return _filter


@pass_context
def _localtime_filter(ctx: Any, value: Any, fmt: str = "%d.%m.%Y %H:%M") -> str:
    """Render a UTC instant in the request's display zone (E2 / LOGIC-16).

    The zone comes from ``display_tz`` in the render context, which
    :meth:`Templates._base_context` fills from ``request.state.tz`` (the
    tenant's zone) or the ``DEFAULT_TIMEZONE`` on tenant-less pages.
    ``fmt="iso"`` gives an ISO 8601 string with the local offset — for
    ``<time datetime="…">`` attributes. ``%Z`` prints ``CET`` / ``CEST``.
    Plain dates pass through unconverted; ``None`` renders as ``""``.
    """
    tz = ctx.get("display_tz") if ctx is not None else None
    if fmt == "iso":
        if not isinstance(value, datetime):
            return value.isoformat() if hasattr(value, "isoformat") else ""
        return to_local(value, tz).replace(microsecond=0).isoformat()
    return format_local(value, tz, fmt)


@pass_context
def _localdate_filter(ctx: Any, value: Any, fmt: str = "%d.%m.%Y") -> str:
    """Calendar day of a UTC instant in the display zone (see ``localtime``)."""
    tz = ctx.get("display_tz") if ctx is not None else None
    return format_local(value, tz, fmt)


def _pretty_json_filter(value: Any) -> str:
    """Human-readable JSON for on-page display (audit-log diff detail).

    Jinja's built-in ``tojson`` escapes non-ASCII (``\\u010c`` instead of
    ``Č``) because it targets <script> embedding. Inside a <pre> block the
    autoescaper already handles HTML safety, so we can keep Czech text
    readable (audit F-UX-A-002).
    """
    import json

    return json.dumps(value, indent=2, ensure_ascii=False, default=str, sort_keys=True)


def _qty_input_filter(value: Any) -> str:
    """A quantity in machine format for ``<input type="number">`` values.

    Dot decimal separator, no grouping, no trailing zeros — whatever the
    page locale (for display use the locale-aware ``qty`` filter).

    Examples:
        Decimal('75.000') -> '75'
        Decimal('7.500')  -> '7.5'
        Decimal('0')      -> '0'
        None              -> ''
    """
    if value is None:
        return ""
    if isinstance(value, Decimal):
        # Normalize but guard against scientific notation that
        # Decimal.normalize() can produce for large integers.
        normalized = value.normalize()
        _sign, _digits, exponent = normalized.as_tuple()
        if isinstance(exponent, int) and exponent > 0:
            normalized = normalized.quantize(Decimal(1))
        text = format(normalized, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text or "0"
    return str(value)


def _new_environment(locale: str | None = None) -> Environment:
    """Construct a fresh Jinja2 Environment with translations installed.

    When ``locale`` is None the identity translator is used (msgid passes
    through unchanged). Otherwise the compiled ``.mo`` catalogue for the
    given locale is loaded and installed via ``jinja2.ext.i18n``.
    """
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "htm", "xml"]),
        enable_async=False,
        trim_blocks=True,
        lstrip_blocks=True,
        extensions=["jinja2.ext.i18n"],
    )
    translations = identity_translations() if locale is None else get_translations(locale)
    # ``install_gettext_translations`` is only mutating; after it returns
    # the Environment is effectively immutable for reads / renders as long
    # as nothing else calls it again on the same instance. This module
    # guarantees that — the per-locale cache returns the same instance
    # forever, and nobody outside this module holds a reference.
    env.install_gettext_translations(translations, newstyle=True)  # type: ignore[attr-defined]
    # ``qty`` / ``percent`` / ``timeago`` are locale-bound — each per-locale
    # Environment gets its own closure (``None`` = the English identity).
    env.filters["qty"] = _qty_filter_for_locale(locale or "en")
    env.filters["qty_input"] = _qty_input_filter
    env.filters["percent"] = _percent_filter_for_locale(locale or "en")
    env.filters["filesize"] = _filesize_filter_for_locale(locale or "en")
    env.filters["pretty_json"] = _pretty_json_filter
    env.filters["money"] = _money_filter
    env.filters["note_digest"] = price_note_digest
    env.filters["money_major"] = _money_major_filter
    env.filters["localtime"] = _localtime_filter
    env.filters["localdate"] = _localdate_filter
    # Filter is locale-bound — pass the requested locale through (default
    # to "en" identity catalog when locale is None at module-build time).
    env.filters["timeago"] = _timeago_filter_for_locale(locale or "en")
    return env


def build_jinja_env() -> Environment:
    """Back-compat entry point for callers that want a single Environment.

    Returns an Environment wired up with the *identity* translator — good
    for template-validation / compile-time checks. Real per-request
    rendering goes through :class:`Templates` which picks a per-locale
    cached Environment.
    """
    return _new_environment(locale=None)


def _powered_by_url(settings: Settings, request: Request) -> str:
    """Footer link for the tenant resolved on this request (or ``""``)."""
    try:
        from app.urls import powered_by_url

        return powered_by_url(settings, getattr(request.state, "tenant", None))
    except Exception:  # pragma: no cover - a footer must never break a page
        return ""


class Templates:
    """Thin wrapper exposing `render()` and `render_block()` with app context.

    Mirrors the ergonomics of Starlette's `Jinja2Templates` but goes through
    our own per-locale cached environments so translations never race
    between concurrent requests.
    """

    def __init__(self, env: Environment, settings: Settings) -> None:
        # ``env`` is kept for tests / introspection that reach inside; it
        # is the identity-translator instance returned by build_jinja_env()
        # and is used only when no locale is known.
        self.env = env
        self.settings = settings
        self._envs: dict[str, Environment] = {}
        self._envs_lock = threading.Lock()

    def _get_env_for_locale(self, locale: str) -> Environment:
        """Return the cached, immutable Environment for ``locale``.

        Builds + caches on first access; subsequent calls are a plain
        dict lookup. A lock protects first-time insertion from racing.
        """
        cached = self._envs.get(locale)
        if cached is not None:
            return cached
        with self._envs_lock:
            cached = self._envs.get(locale)
            if cached is None:
                cached = _new_environment(locale=locale)
                self._envs[locale] = cached
        return cached

    def _base_context(self, request: Request, extra: dict | None = None) -> dict:
        csrf_value = getattr(request.state, "csrf_token", "")

        def csrf_input() -> Markup:
            return Markup(f'<input type="hidden" name="csrf_token" value="{csrf_value}">')

        locale = getattr(request.state, "locale", self.settings.default_locale)

        # Detect an active platform session so templates can surface a
        # "switch portal" link when the visitor came in via /platform/login
        # or signup. Cheap — just a cookie read + HMAC verify, no DB hit.
        has_platform_session = False
        is_platform_admin = False
        if self.settings.feature_platform:
            try:
                from app.platform.session import read_platform_session

                sess = read_platform_session(request, self.settings.app_secret_key)
                if sess is not None:
                    has_platform_session = True
                    is_platform_admin = sess.is_platform_admin
            except Exception:
                # Defensive: a stale / malformed cookie must not break page
                # render. read_platform_session already swallows signature
                # errors; this is belt-and-braces.
                has_platform_session = False

        # Absolute URL to the platform-admin dashboard on the apex.
        # Rendering it inside a tenant subdomain would work (same web
        # app behind the wildcard Caddy), but we want the "⚙ Platform
        # admin" link in the avatar menu to visibly *leave* the tenant
        # portal and land on the operator surface. Falls back to a
        # relative path on single-host dev.
        platform_admin_url = "/platform/admin/dashboard"
        apex = (self.settings.platform_cookie_domain or "").strip().lstrip(".")
        if apex and "." in apex:
            platform_admin_url = f"https://{apex}/platform/admin/dashboard"

        context: dict = {
            "request": request,
            "app_version": __version__,
            # Cache-buster for /static URLs: build id or static-dir content
            # hash, so every deploy that changes CSS/JS gets new URLs.
            "asset_version": getattr(request.app.state, "asset_version", __version__),
            "app_env": self.settings.app_env,
            "url_for": request.url_for,
            "csrf_token": csrf_value,
            "csrf_input": csrf_input,
            "locale": locale,
            # Display zone for the ``localtime`` / ``localdate`` filters.
            "display_tz": request_tz(request),
            "feature_platform": self.settings.feature_platform,
            "has_platform_session": has_platform_session,
            "is_platform_admin": is_platform_admin,
            "platform_admin_url": platform_admin_url,
            "status_page_url": self.settings.status_page_url or None,
            # "Powered by Assoluto" footer for customer contacts (MKT-9);
            # empty string hides it. See app.urls.powered_by_url.
            "powered_by_url": _powered_by_url(self.settings, request),
            # E1 early access, for the public pages (banner, "Start free"
            # CTAs, meta/JSON-LD). ``.active`` turns false by itself once
            # EARLY_ACCESS_UNTIL has passed.
            "early_access_offer": early_access_info(self.settings.early_access_until, locale),
            # Public demo host (E3): banner + "Create your own portal".
            # Set by app.demo.guard.PublicDemoMiddleware, False elsewhere.
            "public_demo": bool(getattr(request.state, "public_demo", False)),
            "public_demo_signup_url": getattr(request.state, "public_demo_signup_url", ""),
        }
        if extra:
            context.update(extra)
        return context

    def _pick_env(self, request: Request) -> Environment:
        locale = getattr(request.state, "locale", self.settings.default_locale)
        return self._get_env_for_locale(locale)

    def render(
        self,
        request: Request,
        template_name: str,
        context: dict | None = None,
    ) -> str:
        """Render a full template to a string."""
        env = self._pick_env(request)
        template = env.get_template(template_name)
        return template.render(self._base_context(request, context))

    def render_block(
        self,
        request: Request,
        template_name: str,
        block_name: str,
        context: dict | None = None,
    ) -> str:
        """Render a single named block from a template (for HTMX fragments)."""
        env = self._pick_env(request)
        return render_block(
            env,
            template_name,
            block_name,
            **self._base_context(request, context),
        )
