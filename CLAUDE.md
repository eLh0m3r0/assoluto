# CLAUDE.md — AI-assisted development guide

This file captures conventions and gotchas discovered during the
development of this codebase. It serves as context for AI coding
assistants (Claude Code, Copilot, Cursor) and for human developers
coming to the project fresh.

## Repo layout at a glance

```
app/           Python package — the FastAPI application
  main.py      App factory, lifespan (scheduler), error handlers, middleware
  config.py    Pydantic Settings — every ENV var the app reads
  deps.py      FastAPI dependencies: tenant resolver, RLS-scoped DB session,
               principal (User | CustomerContact) resolver
  models/      SQLAlchemy ORM; every tenant-scoped model inherits TenantMixin
  services/    Pure business logic; no HTTP, no Request
  routers/     Thin HTTP handlers; call services, render templates
  security/    passwords.py, tokens.py, csrf.py, session.py
  storage/     S3 (boto3) helper
  email/       SMTP sender + Jinja email templates
  tasks/       Background task bodies (email, thumbnails, periodic cleanup)
  templates/   Jinja2 HTML (base, auth, orders, customers, products, assets, admin, errors, platform)
  platform/    Opt-in SaaS package (Identity, TenantMembership, platform admin)
migrations/    Alembic (0001-0013 core, 1001+ platform/billing and everything since)
scripts/       CLI tools: create_tenant, seed_dev, build_tailwind
tests/         560+ tests (pytest-asyncio, httpx ASGITransport, moto for S3)
```

## Critical patterns to understand

### 1. Two DB roles

- `portal` = table owner. Used by Alembic, CLI scripts, periodic tasks.
  **Bypasses RLS** (Postgres doesn't apply RLS to table owners).
- `portal_app` = non-owner. Used by the running app.
  **Subject to RLS** on every tenant-scoped table.

The `get_db` dependency in `deps.py` opens a session as `portal_app`
and calls `set_config('app.tenant_id', tid, true)` so every query in
the request is automatically filtered to the current tenant.

### 2. BackgroundTasks + explicit commit

FastAPI runs BackgroundTasks inside `await response(send)`, which
executes **before** the request-scoped dependency cleanup (and therefore
before `get_db`'s session commit). Without an explicit `await db.commit()`
the background task's fresh session won't see the just-written rows.

**Every endpoint that schedules a background task reading from DB must:**
1. Build notification payloads while the session is still open.
2. `await db.commit()` explicitly.
3. Then `background_tasks.add_task(...)`.

See `app/routers/attachments.py:upload_attachment` and
`app/routers/orders.py:orders_transition` for the canonical pattern.

### 3. CSRF double-submit

- `CsrfCookieMiddleware` (pure ASGI) stamps the `csrftoken` cookie.
- `verify_csrf` (FastAPI dependency) validates on POST. Reads
  `request.form()` safely (Starlette caches parsed FormData).
- Every router uses `dependencies=[Depends(verify_csrf)]`.
- Every template form includes `{{ csrf_input() }}`.
- Tests use `CsrfAwareClient` (in `conftest.py`) which auto-injects
  the token into POST requests.

### 4. set_config vs SET LOCAL

asyncpg does not support bind parameters in `SET LOCAL`. Use
`set_config('app.tenant_id', :tid, true)` instead (the third arg
`true` = `is_local`). Wrapped in `deps.set_tenant_context()`.

### 5. Tenant-scoped unique constraints + NULL

Postgres UNIQUE treats two NULLs as distinct. The product catalog's
`UNIQUE(tenant_id, customer_id, sku)` doesn't prevent duplicate SKUs
when `customer_id IS NULL`. App-level check in
`product_service.create_product()` handles this.

### 6. Platform package isolation

`app/platform/` is opt-in via `FEATURE_PLATFORM=true`. Core (`app/`)
**never** imports from `app.platform`. The `install(app)` hook in
`app/platform/__init__.py` registers routes only when the flag is on.
The test `test_platform_routes_not_mounted_when_flag_off` enforces this.

Platform admin is **an operator role, not a super-user**. A platform
admin has tenant CRUD + aggregate metrics, but accessing a tenant's
business data still requires an explicit `TenantMembership`. The
opt-in path is `/platform/admin/tenants/{id}/support-access` —
creates a User row in the target tenant, a `TenantMembership` with
`access_type='support'`, and an audit event
`platform.support_access_granted` in the target tenant's log. The
revoke flow is symmetric. Never add a code path that silently lets a
platform admin read tenant data without going through this grant.

### 7. i18n — `_t` vs `gettext`, `%%` escaping

User-visible strings flow through **two different helpers**:

- Jinja templates: `{{ _("...") }}` — standard gettext alias.
- Python code: `_t(request, "...")` from `app.i18n` (the `request`
  argument picks the locale). Using `_()` in Python is an error —
  `app.i18n` does not define it.

Because Babel's default keywords don't include `_t`, **`pybabel
extract` blindly will mark every `_t`-only msgid as obsolete** and
you'll ship the app in English even after a "full translation pass".
This bit us twice. The fix is already in `babel.cfg`:

```ini
python_keyword = _t:2 _ gettext ngettext:1,2
```

Safe extract + compile workflow:

```bash
uv run pybabel extract -F babel.cfg -k _t:2 -k _ -k gettext \
  -k 'ngettext:1,2' -o app/locale/messages.pot .
uv run pybabel update -i app/locale/messages.pot -d app/locale
uv run pybabel compile -d app/locale
```

**Never hand-write a different keyword list** — the command above
is the one that matches the source. Verify by grepping the PO
catalog afterwards for strings you know exist in Python (e.g.
`Invalid email or password.`) — they must NOT be under `#~ msgid`
(obsolete).

**`%%` trap.** Jinja's i18n extension runs `rv % variables` on the
gettext-returned string. A translated message containing a bare `%`
(e.g. `'≥90 % včas'`) will try to interpret `%v` as a format spec
and raise `ValueError: unsupported format character`. Rules:

- If the msgid has `%%`, **the msgstr must also have `%%`** for any
  literal `%`.
- Prefer the split-form pattern
  `{{ _('On time') }}: {{ value }}` over
  `{{ _('On time %(v)s') % {'v': value} }}` — simpler to translate
  and immune to the `%%` trap.

### 8. Authenticated-state redirects

Every GET page that presents an *unauthenticated* action (log in,
sign up, reset password) **MUST redirect the already-authenticated
visitor somewhere useful** rather than re-rendering the form. The
canonical destinations:

| Page | Target when logged in |
|---|---|
| `/auth/login` (tenant) | `/app` |
| `/auth/password-reset` | `/app/admin/profile` (password change) |
| `/platform/login` | `/platform/select-tenant` |
| `/platform/signup` | `/platform/select-tenant` |
| `/platform/password-reset` | `/platform/select-tenant` |
| tenant `/` (index) | `/app` |

`app/routers/public.py:login_form` does this for the tenant login
already (via `resolve_signed_in`, see §13). Match the pattern for any
new auth-shaped route.

### 9. Flash messages

POST-redirect-GET uses **query-param flashes**, not cookies:

```python
return RedirectResponse(
    url=f"/app/orders?notice={quote('Order submitted')}",
    status_code=303,
)
```

And in templates:

```jinja
{% include "_flash.html" %}   {# renders `notice` / `error` query params #}
```

**Every POST route that mutates data should flash on redirect**, both
on success and recoverable-error paths. Silent redirects hide whether
an action succeeded. This is especially important in platform admin
routes, which historically were silent — audit trails help the
operator verify, but a one-shot UI flash is the immediate feedback.

### 10. CSP form-action for cross-subdomain handoffs

`form-action 'self'` blocks *redirect chains* following a form POST
that cross origins. When the platform `/switch/{slug}` endpoint
redirects from the apex to `{slug}.apex/platform/complete-switch`,
`form-action 'self'` cancels the redirect and the user silently
stays on the previous page.

`SecurityHeadersMiddleware` takes a `subdomain_apex` argument (wired
from `settings.platform_cookie_domain`) that extends `form-action`
with `https://*.{apex}`. Single-host dev keeps the tighter `'self'`
policy. Don't hand-edit the CSP string in `headers.py` without
running the /switch flow end-to-end afterwards.

### 11. Deploy & env vars — single source of truth

Production secrets live in `/etc/assoluto/env` on the VPS (mode 600,
deploy-owned). The production compose file uses
`env_file: - /etc/assoluto/env` so **every variable flows through
automatically** — no per-var mapping in
`docker-compose.prod.yml`. Compose-level `${VAR:?}` assertions
remain for hard operator requirements (APP_SECRET_KEY,
DATABASE_URL passwords, S3/SMTP).

`deploy-production.yml` does `git reset --hard origin/production`
before `docker compose up` so **compose-file changes in the repo
propagate on every deploy** — there is no manual copy step.

**Release flow:** feature branch → PR → `main` → `git merge --ff-only
origin/main` on `production` → push. The deploy's `ci-gate` job waits
for a green `CI` run on `main` for that exact SHA and refuses anything
else, so never commit to `production` directly. Each deploy dumps the
DB to `~deploy/predeploy-backups/` before migrating and rolls back to
the previous image if `/healthz` never goes green. Only `main` and
`production` are long-lived; delete feature branches after merge.

When you add a new setting:
1. Add the Pydantic field in `app/config.py` with a safe default.
2. Document in `.env.example`.
3. Operator edits `/etc/assoluto/env`. Done — no compose edit.

Deployment-fixed overrides (e.g. `APP_ENV: production`) stay in
`docker-compose.prod.yml` because they must not be operator-tunable.

### 12. When to write a plan doc vs just do it

For polish passes that span 5+ pages or 3+ templates, **audit first,
write a plan document, then implement**. Examples of past audits in
commit history: `feat(ux): round-2 polish`, `UX audit — independent
app walkthrough`. Two benefits:

1. The user can reorder / trim scope before you spend hours on the
   wrong priority.
2. You notice connections between fixes (e.g. "auth redirects + nav
   polish both need a new flash-on-redirect helper" — saves
   duplicate work).

One-line bug reports (`X broken, please fix`) can skip the plan.

**Reusable audit pipeline.** Three Claude Code skills in
`.claude/skills/` give the founder repeatable multi-perspective
audits:

* `/audit` — fans out four parallel sub-agents (UX with Chrome, Backend,
  Security, Business) and consolidates findings into
  `docs/audit-runs/<date>/findings.md`.
* `/audit-fix` — applies every `Auto-fixable: yes` finding from the
  latest run; one logical batch per commit; pushes to production;
  updates statuses in place.
* `/audit-verify` — re-runs the audit and diffs against the previous
  run, marking `resolved` / `persisted` / `regressed` / `new`.

Skill files live at `.claude/skills/<name>/SKILL.md` (directory-
based — Claude Code's modern format; the deprecated
`.claude/commands/<name>.md` flat-file path doesn't reliably load).
Sub-agent definitions live in `.claude/agents/{ux,backend,security,
business}-auditor.md` (flat files). Each agent carries the per-
perspective rules so agents stay focused (e.g. UX auditor is
forbidden from submitting any mutating POST against prod). Audit-
trail docs live in `docs/audit-runs/` (committed — see the
`README.md` there).

Full portable recipe — including the migration story from `.claude/
commands/` to `.claude/skills/<name>/SKILL.md` — is in
`docs/AUDIT_PIPELINE.md`. Hand that file to any other Claude session
to recreate the same pipeline in another repo.

### 13. Session cookie is tenant-scoped — verify on every read

``read_session(...)`` only checks the signature, not the ``tenant_id``
embedded in the payload. Cookies are set without a ``Domain`` attribute
(host-only), so in a correctly configured browser they can't cross
subdomains. But callers on public pages (``/``, ``/auth/login``,
``/auth/password-reset``) MUST additionally verify
``session.tenant_id == tenant.id`` or they produce
``ERR_TOO_MANY_REDIRECTS``: public route sees a decodable cookie →
redirects to ``/app`` → ``get_current_principal`` rejects the tenant
mismatch → 401 → bounces to ``/auth/login`` → sees the cookie again.

**A matching tenant is not enough either.** A cookie can be correctly
signed, belong to this tenant and still be dead: signed out on another
device, password changed, account disabled, customer archived (all bump
or check ``session_version`` / ``is_active``). The public pages used to
redirect on signature + tenant only, so every *other* device of that
person looped between ``/app`` and ``/auth/login`` until the cookie
expired (audit 2026-12-22, F-UX-001). The rule:

* a public page that redirects signed-in visitors asks
  :func:`app.deps.resolve_signed_in`, which applies exactly the checks of
  ``get_current_principal`` — never decode the cookie yourself;
* when it answers ``None``, render the page and call
  :func:`app.security.session.clear_dead_session` on the response so the
  zombie cookie doesn't come back.

The platform pages do the same through ``get_current_identity``.

### 14. Recovery tokens must be single-use

Password-reset, invitation-accept and staff-invitation tokens MUST
become invalid after their first successful consumption. Otherwise an
attacker who briefly has the URL (email intercepted, shared computer,
screenshot) can replay it within the TTL to overwrite the victim's
password on their behalf.

Two patterns are in use:

* **Session-version embedding** (password reset): include the
  principal's current ``session_version`` in the token payload; on
  consume, reject if ``token.sv != row.session_version`` and bump
  after the mutation so the second attempt fails. Any unrelated
  ``session_version`` bump (manual password change, admin reset,
  contact accepting a fresh invite) also invalidates in-flight tokens.
* **State flag check** (invitations): refuse acceptance when the row
  already has ``password_hash IS NOT NULL`` (staff) or
  ``accepted_at IS NOT NULL`` (customer contact).

Both patterns are at the service layer so bypassing the UI by posting
directly to the endpoint still hits them.

### 15. Docker Compose env-var precedence: ``environment:`` wins over ``env_file:``

When a service declares both, values from the ``environment:`` block
override anything with the same key in an ``env_file:``. Our base
``docker-compose.yml`` hard-codes a few dev defaults (``SMTP_PORT``,
``SMTP_HOST``) in its ``environment:`` block. Production can't rely on
merely listing an override in ``/etc/assoluto/env`` — we hit this
once when prod emails silently timed out because the Brevo port in
env_file was shadowed by ``SMTP_PORT: "1025"`` in base.

The pattern in ``docker-compose.prod.yml`` is: anything the operator
needs to tune MUST be explicitly re-listed in the prod overlay's
``environment:`` as ``${VAR:?}``. That does two things — (a) the
``${VAR:?}`` expansion reads from the env file that the compose CLI
is already consuming via ``--env-file /etc/assoluto/env``, so the
operator value wins; (b) a missing value loudly fails compose at
``up`` time instead of silently shipping a broken container. See the
``SMTP_PORT`` comment in the overlay for the standing example.

### 16. TRUSTED_PROXIES must list the reverse-proxy container network

slowapi defaults to ``request.client.host`` which in a docker-
compose deployment is the Caddy container IP — i.e. one global
bucket for every external client. ``TRUSTED_PROXIES`` tells
``app.security.rate_limit._client_ip`` when to believe the
``X-Forwarded-For`` header. Empty = don't trust anything = every
request looks like it's from the proxy.

For the docker-compose + Caddy deploy, trust the RFC1918 container
bridge ranges:

```
TRUSTED_PROXIES=172.16.0.0/12,10.0.0.0/8
```

An attacker can't get a source IP in those ranges into our front-
facing Caddy, so honouring XFF from there is safe. Add Cloudflare's
published ranges if you stand up a CDN in front.

### 17. Plans: DB owns structure, env owns Stripe price IDs

Subscription plans (Starter, Pro, …) are rows in ``platform_plans``
seeded by migration ``1003_billing``. ``platform_subscriptions.plan_id``
is a foreign key to that row — so the plan row is stable long-term,
even if prices or limits change later (new revision = new row).

What lives **where**:

* **DB** (``platform_plans``): code, name, ``monthly_price_cents``,
  currency, ``max_users`` / ``max_contacts`` / ``max_orders_per_month``
  / ``max_storage_mb``, ``is_active``. Seeded by the migration;
  edited via ``psql`` today, admin UI later.
* **ENV** (``STRIPE_PRICE_STARTER`` / ``STRIPE_PRICE_PRO``): Stripe
  price IDs. They rotate per environment (test vs. live) and the
  operator should be able to flip them without a migration.
  ``_sync_stripe_prices_from_env`` (in ``app.main``) UPSERTs these
  into ``platform_plans.stripe_price_id`` at boot; empty env leaves
  the existing value alone, so staging can stay unconfigured.
* **Templates** (``pricing.html``): marketing copy + headline prices.
  Treat as editorial content; commit changes via git, not DB edits.

Plan limits are enforced by ``ensure_within_limit`` (see
``app.platform.usage``) called from the four creation services
(``invite_tenant_staff``, ``invite_customer_contact``,
``create_order``, ``create_attachment_row``). Throws
``PlanLimitExceeded`` when ``current + delta > limit``; caught by a
global exception handler in ``app.main`` and rendered as a friendly
402 page with an Upgrade CTA. Tenants without a subscription (self-
hosted, pre-billing signup) skip the check and stay unlimited.

### 18. Order status: staff are unrestricted, the backfill pays for it

``STAFF_ALLOWED_TRANSITIONS`` lets a tenant user move an order from any
status to any other. **Do not re-narrow this graph.** It was a
one-step-forward / one-step-back chain until we traced why: the
restriction was never a business rule, it was compensating for the fact
that leaping across the pipeline skipped the per-status side effects, so
a DRAFT → DELIVERED jump left ``delivered_at`` NULL and the order
vanished from the SLA report in ``app.services.sla_service``.

The invariant that replaced it lives in
``order_service._backfill_milestones``: **landing on a pipeline status
fills in the milestone data for every step passed over, and never
overwrites a stamp that already exists.** Real shops need the freedom —
an order agreed by phone goes DRAFT → CONFIRMED, a courier collecting
off the machine goes IN_PRODUCTION → DELIVERED.

Consequences to keep in mind:

* **Adding a new milestone side effect?** Add it to
  ``_backfill_milestones`` too, keyed on ``pipeline_rank >= …``, or
  jumps will silently skip it — the exact bug the old graph was hiding.
* ``CANCELLED`` is **off-pipeline**: ``pipeline_rank`` returns ``None``
  for it. Branch on that rather than defaulting to ``0`` — cancelling
  an order is not "moving it back to draft".
* Backward moves deliberately keep ``delivered_at``, so toggling
  DELIVERED off and on does not move SLA numbers.
* Customer contacts stay on the tight ``CONTACT_ALLOWED_TRANSITIONS``
  graph. The freedom is an operator privilege; a customer must not be
  able to mark their own order delivered.

The UI is a pipeline stepper (``orders/detail.html``, view-model in
``orders._status_pipeline``) rather than a row of buttons. The old row
labelled moves by *target status alone*, so a backward CONFIRMED →
QUOTED move rendered as a blue button reading "Quote", identical to a
step forward — that was the whole reported complaint. Two rules keep it
honest: ``STATUS_LABELS`` (nouns) label positions, ``STATUS_ACTIONS``
(verbs) label only the primary CTA; and any move that skips steps or
goes backwards carries ``data-confirm`` (handled by the delegated
listener in ``static/js/app.js`` — CSP forbids inline ``onsubmit``).

**The order row is the lock.** ``add_item``, ``update_item``,
``remove_item`` and ``transition_order`` start with
``order_service.lock_order`` (``SELECT … FOR UPDATE`` + refresh), so a
price edit can never slip past a confirmation running at the same time.
A new function that writes items, totals or status must do the same.

**Item autosave is per field.** Every input in ``orders/_item_row.html``
posts only itself plus ``base_<field>``, the value it had when the page
last heard from the server; if the stored value differs, the save is
refused with 409. The response (``orders/_item_saved.html``) contains
out-of-band fragments and **never the inputs themselves**: replacing the
row used to eat what the user was typing. Covered in a real browser by
``tests/test_item_autosave_browser.py``.

In ``app.js`` an input whose value is not stored carries ``data-unsaved``
until *that input* saves; status buttons wait for running saves and refuse
while any input is unsaved. Don't clear a row's error from another field.

**Confirmation is a record.** ``_stamp_confirmation`` stores the total,
who confirmed and the price note valid at that moment; show the note via
``effective_price_note(order, tenant)``, not the tenant's current one.
The confirm form posts ``price_note_seen`` next to ``expected_total``; a
note changed meanwhile is refused as ``QuoteChanged``. ``confirmed_price_basis`` (net / gross) is what
the accounting exports use for that order. Stepping back from production to
CONFIRMED keeps the original record; only a move from before CONFIRMED
stamps a new one.

**Customers see prices from QUOTED on** (and in their own draft).
``order_service.contact_sees_prices`` is the only place that decides; every
view, export, document or answer that shows a price to a contact asks it.

**Attachments.** ``attachment_service.upload_open`` decides who may
upload when (contacts: DRAFT only; staff: anything but CANCELLED) and
both the page and the route ask it. ``is_internal`` files are invisible
to contacts everywhere: list, download, thumbnail, e-mail, activity feed.
File types are judged by extension (``is_allowed_upload``), never by the
browser's claim, and only PNG / JPEG / WebP bytes may reach Pillow.

### 19. Notifications: consent is absolute, everything else yields

``app/services/notification_service.py`` resolves every order
notification through one function, :func:`_select`, applying three
filters in decreasing strength:

1. **consent** — ``notification_prefs["events"][<event>]``. A *hard*
   filter. A recipient who switched an event off is never re-added, for
   any reason.
2. **relevance** — ``notification_prefs["scope"]``: ``all`` vs
   ``involved`` (staff: assigned to me, **plus anything unassigned** —
   untriaged work belongs to everyone; contact: I created / commented /
   uploaded / moved it).
3. **reachability** — they have accepted their invitation, so the link
   in the mail opens something.

**Filters 2 and 3 yield when they would empty the audience.** That
invariant is the whole design. It lets scope be tightened aggressively
without ever producing "the customer heard nothing about their own
order" — which is exactly the bug that appeared when reachability was
first written as a hard eligibility rule.

Never make consent yield. Never turn a soft filter hard "to be tidy".

Other things to keep in mind:

* **``STAFF_EVENTS`` covers both roles.** The original bug was
  ``_staff_recipients`` filtering ``role == TENANT_ADMIN`` while
  ``tenant_staff`` is the *default* role and the pre-selected option in
  the invite form — so Operators, the people actually running
  production, were the only ones never told an order arrived. Do not
  reintroduce a role filter here; use ``scope`` if somebody wants less.
* **Adding an event** = one ``NotificationEvent`` member, one entry in
  ``STAFF_EVENTS`` / ``CONTACT_EVENTS``, one email template triple named
  after the enum *value*, one builder call site. No new dataclass and no
  new task function — ``send_order_notification`` dispatches on
  ``payload.template``.
* **One payload = one recipient.** Builders return
  ``list[OrderNotification]``. ``merge_for_digest()`` then collapses
  same-recipient, same-event payloads into one ``order_digest`` mail;
  the bulk-transition endpoint is the only caller today.
* **``notification_prefs`` is shared with the GDPR eraser**, which
  writes ``_gdpr_erased_at`` into the same column. The parser ignores
  unknown top-level keys — keep it that way.
* **Preference forms are checkbox groups**, so an absent field means
  "off", not "unchanged". Every page that renders the macro must render
  the whole group, and must pass ``notification_prefs`` on *every*
  render path including validation-error re-renders (see
  ``tenant_admin._profile_context``).

* **Every customer mail needs an answerable ``Reply-To``.** Resolve it
  with ``app/services/reply_address.py``; never use the acting staff
  member's own address, customers don't see it anywhere else. When there
  is no address, ``no_reply_hint`` prints a line saying so. Mail to staff
  replies to whoever acted.

Full rationale: ``docs/NOTIFICATIONS_REDESIGN_2026-08-19.md``.

### 20. Git authority: no trunk writes on your own, but the operator may command them

Standing rule from the operator (Václav), recorded 2026-07-26:

> **Never push to main/master, force-push, or merge ON YOUR OWN
> WITHOUT DIRECT COMMAND. YOU MAY HOWEVER DO IT BASED ON DIRECT
> COMMAND FROM THE OPERATOR.**

The distinction is *initiative*, not the operation. Read it as:

* **On your own** — ship to a feature branch and open a PR. Never
  land on ``main`` or ``production``, never force-push, never merge
  as a side effect of "finishing the task". Don't infer authority
  from the fact that a merge would be convenient or that CI is green.
* **On a direct command from the operator** — "merge it", "nasaď to do
  produkce", "push to main" — that *is* the authorization. Carry it
  out; don't bounce it back as a command for them to paste. Raising a
  concern once is fine; if they reaffirm, it's their call and their
  repo.
* A command authorizes *that* action, not a standing licence. The next
  merge needs its own instruction.

Before executing a commanded trunk write, verify and report: CI status,
whether the move is a fast-forward (``git merge-base --is-ancestor``),
and whether the diff contains migrations. Then watch the deploy through
to green rather than declaring victory at ``git push``.

Deploy mechanics live in §11 — pushing to ``production`` is what fires
``deploy-production.yml``.

### 21. Public demo: new routes must be classified

``PUBLIC_DEMO_TENANT`` (E3) turns one seeded tenant into a playground
anyone can enter via ``/demo`` as its admin or as a client admin. The
guard is ``app/demo/guard.py`` — a pure-ASGI middleware that is inert for
every other host. Two rules for anyone adding features:

* **A new route that changes accounts, credentials, invitations, tenant
  settings, or exports personal / whole-portal data** must be added to
  ``_BLOCKED`` in ``guard.py`` (and to the parametrised list in
  ``tests/test_public_demo.py``). Everything else is allowed by default —
  the demo exists to show orders, quotes and production.
* **A new outbound mail** must go through ``app.tasks.email_tasks``
  (``_render_and_send``) and, if it is sent outside a request, carry the
  ``tenant_id`` — that is where demo mail is dropped. A direct
  ``sender.send`` bypasses it.

The data comes from ``app/demo/seed.py`` (``python -m app.demo.seed``),
re-run nightly by ``app/tasks/demo_reset.py``. Operator docs:
``docs/OPERATOR_PLAYBOOK.md`` §9.

### 22. Rebuild Tailwind after template edits

``app/static/css/app.css`` is committed and is what local dev, screenshots
and browser E2E load; production rebuilds it in Docker. It drifted for
months once (classes like ``md:table-cell`` missing locally), which made a
whole round of visual review chase phantom bugs. After changing classes in
templates or ``app/static/js``, run ``./scripts/build_tailwind.sh`` and
commit the result — CI fails on a stale build.

### 23. Signup creates nothing until the mailed link is used

``POST /platform/signup`` stores a ``PendingSignup`` and mails a link.
``/platform/signup/complete`` creates the tenant, user and identity, already
verified (``app/platform/pending_signup.py``). Keep it that way: when the form
created portals at once, bots made dozens with strangers' addresses.

* The browser that sent the form gets a ``SIGNUP_SENT`` token, the mail a
  ``SIGNUP_COMPLETE`` one. Never put the second into a page, a redirect or a
  log: it is the proof of access to the mailbox.
* The terms are accepted in step two, by the person who proved the mailbox.
  A tick on the public form would be a stranger's consent.
* The signup mail repeats nothing typed into the form. It may go to a
  stranger, and would carry a spammer's text in our name.
* A subdomain is not reserved by the form. Step two asks for another one.
* Turnstile (``app/security/turnstile.py``) is on when both keys are set and
  lets people through when Cloudflare fails. Only the signup page's CSP
  admits Cloudflare (``headers.signup_csp``).
* Tests sign up with ``tests/signup_helper.sign_up``; an unverified identity
  exists only in accounts from before January 2027 (``make_unverified``).

## Test fixtures quick reference

| Fixture | Needs PG | What |
|---|---|---|
| `client` | no | ASGI client, no tenant |
| `tenant_client` | yes | ASGI client, `X-Tenant-Slug: 4mex`, with seeded demo tenant |
| `owner_engine` | yes | Async engine as `portal` owner (bypasses RLS) |
| `demo_tenant` | yes | Pre-created `4mex` TenantRef |
| `wipe_db` | yes | Deletes all data before/after test |
| `mock_s3` | no | In-process moto S3 with pre-created bucket |
| `platform_client` | yes | ASGI client with `FEATURE_PLATFORM=true` |

All clients are `CsrfAwareClient` instances — POST requests automatically
include the CSRF token.

## Common commands

```bash
uv run pytest -q                          # full suite
uv run pytest tests/test_orders_flow.py   # one file
uv run pytest -m "not postgres"           # unit only
uv run ruff check . --fix                 # lint + fix
uv run ruff format .                      # format
uv run alembic upgrade head               # apply migrations
uv run alembic history                    # show migration chain
python -m scripts.create_tenant <slug> <email>
python -m scripts.seed_dev
```
