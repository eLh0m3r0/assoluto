# Live tests (orchestrator) — run 2026-12-22-1701

Local server at `1b1db92`, real Postgres with the `portal_app` role (RLS on), mock S3
(moto), local SMTP sink, four seeded tenants. A second instance ran with
`PUBLIC_DEMO_TENANT` set. Production got read-only GET/HEAD requests only. No exploit was
built or run.

## Findings

### F-LIVE-001 — Outdated Pillow decodes files from anonymous visitors and customers
- **Where**: `uv.lock` (pillow 12.3.0), `app/tasks/thumbnail_tasks.py:45`
- **Severity**: P0
- **Auto-fixable**: yes (upgrade + format allow-list)
- **Description**: `pip-audit` lists 43 published advisories for Pillow 12.3.0;
  almost all are fixed in 13.0.0. Three groups matter here:
  (a) CVE-2026-112403: a crafted JPEG passed to `thumbnail()` can corrupt heap memory,
  "potentially allow code execution"; (b) GHSA-78g4-xqwv-q3g8: heap write overflow in the
  bundled OpenJPEG; (c) CVE-2026-112897 / -112404: a crafted TIFF returns fragments of
  process memory as pixels, which our app then hands back as the thumbnail. The web app is
  one process that serves all tenants. `Image.open()` is called without `formats=`, so the
  declared type does not restrict the decoder.
- **Evidence**: benign JPEG 2000, TIFF, BMP, GIF, ICO, PPM, SGI and PCX files uploaded by a
  customer contact as `image/png` were all decoded and got a thumbnail. In the public demo an
  anonymous visitor's JPEG is decoded too (TIFF-as-PNG is refused there by the magic-byte
  check), so group (a) needs no account; production runs that demo at
  `ukazka.assoluto.eu/demo` (HTTP 200).
- **Not proven**: exploitation itself. That production runs 12.3.0 is inferred from the lock
  file at the deployed commit. The local macOS wheel has libjpeg-turbo 3.1.4.1, the affected
  line; the Linux wheel was not inspected.
- **Suggested fix**: merge Dependabot PR #35 (open since 30 Nov, CI green, takes Pillow to
  13.0.0 and Starlette to 1.10.0) after a review, and pass
  `formats=("PNG", "JPEG", "WEBP")` to `Image.open`. Until then, uploads in the public demo
  can be switched off.

### F-LIVE-002 — Anonymous form posts can slow the whole service
- **Where**: starlette 1.0.0 (PYSEC-2026-249), `app/main.py:340`, `app/security/body_limit.py`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: the 51 MB body limit applies to every POST, including login. This Starlette
  version ignores its field limits for urlencoded forms, and parsing happens before the CSRF
  check and the rate limiter.
- **Evidence**: one 10 MB anonymous POST to `/platform/login` took 6.8 s, while `/healthz`
  waited up to 0.5 s. Six parallel 5 MB posts took 17.6 s with a median `/healthz` of 2.3 s
  (normally under 0.1 s). The service slows down; it did not stop.
- **Suggested fix**: the Starlette upgrade (same PR #35) plus a body limit of about 1 MB on
  every route except uploads.

### F-LIVE-003 — No alert when a dependency becomes vulnerable
- **Where**: GitHub repository settings, `.github/workflows/`
- **Severity**: P2
- **Auto-fixable**: partly (CI step yes, repository setting no)
- **Description**: Dependabot *alerts* are disabled (the API says so), and CI has no
  vulnerability scan. The security fix sat unmarked inside a routine 19-package PR for three
  weeks.
- **Suggested fix**: enable Dependabot alerts and security updates; add a scheduled `pip-audit`.

### F-LIVE-004 — Login is limited per IP address only
- **Where**: `app/routers/public.py:215`
- **Severity**: P3
- **Auto-fixable**: yes
- **Evidence**: from one address the 21st attempt gets 429. 25 wrong passwords for one account
  from 25 addresses: no 429.
- **Suggested fix**: add a per-account limit or growing delay.

### F-LIVE-005 — The upload block list misses files it means to stop
- **Where**: `app/services/attachment_service.py:52`
- **Severity**: P3
- **Auto-fixable**: yes
- **Evidence**: as `application/octet-stream`, `.xls` and `.doc` (which can carry macros),
  `.wsc`, `.ade`, `.command`, `.apk`, `.deb`, `.rtf`, `.one` and `a.exe` followed by a
  no-break or zero-width space were accepted. Downloads are always forced as attachments.
- **Suggested fix**: accept `octet-stream` only for the known CAD and archive extensions.

### F-LIVE-006 — Customers see prices while the supplier is still typing them
- **Where**: `app/templates/orders/_total_card.html:40-48`, `app/templates/orders/detail.html`
- **Severity**: P2 (decision for the operator)
- **Auto-fixable**: no
- **Evidence**: staff set 7777.77 on a *submitted* order; the customer's order page showed it
  before any quote was sent. The card says "not quoted yet", so this looks deliberate, but a
  typo or an internal estimate is visible at once.

## Results for the other auditors' claims

| Finding | Live result |
|---|---|
| F-BE-001 truncated price | **Confirmed on the real page in Chrome.** Quantity changed, then `1234.50` typed at 120–200 ms per key: 5 of 5 runs stored 1234.00 or 123.00, shown as saved. Fine at 40 ms per key, and fine in 5 of 5 repeats where the quantity did not change |
| F-BE-004 staff confirm without a total | Confirmed. A customer with an empty or wrong total is refused, and so is staff with a wrong one; staff with an empty one confirms |
| F-SEC-001 / F-BE-009 customer uploads | Confirmed: accepted in all 8 statuses, including closed and cancelled. Staff can also upload to a cancelled order |
| F-SEC-002 formula in the ZIP export | Confirmed: `=HYPERLINK(…)` from a customer is unchanged in the ZIP's `orders.csv`. The normal CSV export does not have the problem |
| F-SEC-003 old password | Confirmed: after a portal password change the old one still signs in at `/platform/login` and switches into the tenant |
| F-SEC-004 app-role grants | **Not reproduced**: false for all three locally. Depends on how the production role was created |
| F-SEC-005 invitations | Confirmed: one invitation went to two addresses; 40 invitations in a row had no limit |
| F-SEC-006 last admin | Confirmed: the owner erased their account and left a tenant whose only active admin has no password |
| F-BIZ-007 POHODA from queues | Confirmed: `awaiting_quote` and `stale_quotes` listed 4 and 3 orders and the export refused both. List and CSV counts matched in all four queues |

## Clean

- Full test suite: 1170 passed, 2 skipped (XSD files not vendored).
- **Tenant isolation**: 37 object routes called with another tenant's IDs, as admin and as a
  customer contact: all 403/404 (the upload route separately with a real file: 404), data of
  the other tenant unchanged. A session cookie is refused on another tenant's host.
- **Between customers** of one supplier: same 37 routes, nothing readable or changed.
- **Roles**: contacts get 403 on all staff and admin pages; operators get 403 on user
  management, tenant settings and exports.
- Every mutating route has a CSRF check except the signed Stripe webhook.
- Logout, archiving a customer, disabling a user and resetting a password end live sessions.
  Reset links work once and do not reveal whether an account exists.
- No open redirect via `next` or `Referer`; no stored XSS in the six pages tried.
- Private pages send `no-store`; cookies are HttpOnly, SameSite=Lax. API docs are off in production.
- Demo guard: 23 of the 26 sensitive actions tried are blocked, also with a trailing slash and with
  encoded characters. The other three are allowed by design (client details, notification settings).

## Added after the functional audit

| Finding | Live result |
|---|---|
| F-UX-001 redirect loop | **Confirmed independently.** Two sessions, one signs out: the other alternates `/app` 303 → `/auth/login` 303 without end, and `/auth/login` itself is unreachable. Same for staff, contacts and a disabled operator. A browser with no session gets the login form (control) |
| F-UX-003 stale tab | Confirmed: a colleague's 250.00 went back to 100.00 after a note-only save from an older page |
| Note in ux.md on `technolog@fiktivni.example.com` | Not a defect: the seed leaves this contact as invited, without a password |
