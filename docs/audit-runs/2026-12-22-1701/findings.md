# Audit run 2026-12-22-1701

**Tip of tree**: `1b1db92` (`main` = `production`)
**Previous runs**: [2026-10-03-full](../2026-10-03-full/) (last security audit), [2026-12-12-polish](../2026-12-12-polish/)
**Scope and rules**: [BRIEF.md](BRIEF.md) · **Live test evidence**: [live.md](live.md)

> The repository is public. Push these files only together with the fixes.
>
> **Update, same day**: all findings are fixed on branch `fix/audit-2026-12-22` except F-LIVE-006, which waits
> for a decision. Each status names the commit; notes after it say what the operator still has to do.
>
> An independent review of the fixes found eight more faults in them (a failed item save hidden by a later one,
> a held form sent twice, a price note changed while the customer was confirming, …). They are fixed in the last
> commit of the branch, with tests, together with one older bug: stepping an order back from production to
> Confirmed replaced the customer's confirmation with the staff member's.

The 60-day window (since 2026-10-23) holds one release, 52 commits from 12–13 December. Security covered the
whole application, including the October features no security audit had seen.

## Counts

| Perspective | P0 | P1 | P2 | P3 |
|---|---|---|---|---|
| [Functional / UX](ux.md) | 1 | 2 | 15 | 0 |
| [Backend](backend.md) | 0 | 2 | 11 | 0 |
| [Security](security.md) | 0 | 0 | 6 | 7 |
| [Business](business.md) | 0 | 5 | 11 | 0 |
| [Live tests](live.md) | 1 | 0 | 3 | 2 |
| **As filed** | 2 | 9 | 46 | 9 |
| **Unique, after merging** | **3** | **7** | **42** | **9** |

66 filed, 61 unique. F-BE-001 was filed as P1 and is raised to P0 here: it stores a wrong price in the
core workflow at normal typing speed, and it was reproduced by three independent tests.

## Suggested order

1. **Pillow and Starlette** (F-LIVE-001, F-LIVE-002): review and merge PR #35, limit `Image.open` formats.
2. **Redirect loop** (F-UX-001): clear a dead session cookie instead of redirecting.
3. **Item autosave** (F-BE-001, F-BE-002, F-UX-003): one redesign fixes all three. Send only the changed field and
   stop replacing the row the user is typing in. F-BE-003, F-BE-005 and F-UX-004 sit in the same code.
4. **Before 17 January**, when the first early-access reminder goes out: F-BIZ-002, then F-BIZ-001.
   About 1 January is the last day to announce terms or price changes effective 1 February.
5. **Accounts**: F-SEC-003, F-SEC-006, F-SEC-005, then F-SEC-001 and F-SEC-002.
6. **What the December release needs to be complete**: F-BIZ-003, F-BIZ-004, F-BIZ-005, F-BIZ-007.

## Verdict on the 60-day changes

| # | Group | Verdict | Why |
|---|---|---|---|
| 1 | Uploads, ZIP, staff uploads in production | Adjust | A staff photo goes straight to the customer without warning; no author or date |
| 2 | Item autosave | Keep, fix now | Errors are visible, but the new queue can drop an edit (F-BE-002) and older faults corrupt prices |
| 3 | Friendly errors, expired session | Keep | Works; the 400 page hides the reason and typed text is lost |
| 4 | Exports honour the queue | Adjust | CSV matches the list; POHODA refuses two of the four queues and assumes no VAT |
| 5 | Archived customer | Keep | Edit and reorder work; missing from the filter |
| 6 | Bulk status errors | Keep | Order numbers shown; reason missing |
| 7 | Price note, PDF dash, last price | Adjust | The note is not frozen when the customer confirms |
| 8 | Requested date as due date | Keep | Missing from the CSV |
| 9 | Responsive redesign | Keep | No overflow or console errors in 369 page visits; not tested on a real iPhone or iPad |
| 10 | Marketing copy | Keep | Pages still disagree on POHODA, DPA and backup retention |

## P0 — fix first

### [UX] F-UX-001 — Signing out or changing the password on one device locks every other device out with an endless redirect
- status: fixed (a3ac464)
- **Auto-fixable**: yes
- **Where**: tenant portal, every page including `/auth/login`; both roles
- **Detail**: [ux.md](ux.md)

### [BE] F-BE-001 — Typing a price after changing the quantity saves a truncated price, marked "Saved"
- status: fixed (79e30a3)
- **Auto-fixable**: no (changes how the row is swapped; needs a browser check)
- **Where**: `app/templates/orders/_item_row.html:28-34` (`change delay:500ms`, `hx-include="closest tr"`, `hx-swap="outerHTML"`)
- **Detail**: [backend.md](backend.md) · also filed as F-UX-002

### [LIVE] F-LIVE-001 — Outdated Pillow decodes files from anonymous visitors and customers
- status: fixed (2ff0ed3, 85a601d)
- **Auto-fixable**: yes (upgrade + format allow-list)
- **Where**: `uv.lock` (pillow 12.3.0), `app/tasks/thumbnail_tasks.py:45`
- **Detail**: [live.md](live.md)

## P1 — fix this sprint

### [UX] F-UX-003 — Editing only a note in an older tab puts the old price back
- status: fixed (79e30a3)
- **Auto-fixable**: no
- **Where**: order detail, two tabs or two colleagues on the same item
- **Detail**: [ux.md](ux.md)

### [BE] F-BE-002 — The new autosave queue can stall: another row's edit is never sent and shows no error
- status: fixed (79e30a3)
- **Auto-fixable**: no (same fix as F-BE-001)
- **Where**: `app/templates/orders/_item_row.html:30` (`hx-sync="closest tbody:queue all"`, added in `a3f6c14` as the fix for A-7)
- **Detail**: [backend.md](backend.md)

### [BIZ] F-BIZ-001 — 1 February: every unpaid tenant expires at once, and staying depends on an e-mail and a manual click
- status: fixed (4a69d22); operator: announce the date and prices, see OPERATOR_PLAYBOOK §11
- **Auto-fixable**: partly (e-mails and runbook yes; the offer is the operator's decision)
- **Where**: `app/tasks/periodic.py:285-375`, `app/templates/platform/billing/dashboard.html`, `app/email/templates/trial_ending.txt`, `docs/OPERATOR_PLAYBOOK.md`
- **Detail**: [business.md](business.md)

### [BIZ] F-BIZ-002 — A customer paying by invoice is cut off 3 days after "Paid until", without notice; the Terms promise more
- status: fixed (4a69d22)
- **Auto-fixable**: yes
- **Where**: `app/tasks/periodic.py:345-352` and `:415-440`, `app/templates/platform/admin/subscription_edit.html:76-95`, Terms §4 and §9
- **Detail**: [business.md](business.md)

### [BIZ] F-BIZ-003 — A shop-floor photo goes straight to the customer, and nothing on the form says so
- status: fixed (79e30a3)
- **Auto-fixable**: yes for the hint and the author/date; an internal flag needs a small migration
- **Where**: `app/routers/orders.py:939-947`, `app/routers/attachments.py` (upload), `app/services/notification_service.py:707-750`, `app/templates/orders/detail.html` (attachments section)
- **Detail**: [business.md](business.md)

### [BIZ] F-BIZ-004 — The one-click POHODA export assumes the supplier is not a VAT payer, whatever the price note says
- status: fixed (83a3901); each tenant admin chooses the VAT rate once
- **Auto-fixable**: yes
- **Where**: `app/templates/orders/list.html:21`, `app/services/accounting_export.py:113`, `app/routers/exports.py` (`vat_rate` default), `app/templates/admin/exports.html`
- **Detail**: [business.md](business.md)

### [BIZ] F-BIZ-005 — The site sells "who, when, why", but the order never shows who confirmed it
- status: fixed (79e30a3)
- **Auto-fixable**: yes
- **Where**: `app/templates/orders/_total_card.html`, `app/templates/orders/detail.html` (status history), `app/services/pdf_service.py:539-551`; claims on `/` and `/features`
- **Detail**: [business.md](business.md)

## P2 — backlog

### [UX] F-UX-004 — Clearing a price says "Uloženo" but keeps the old price
- status: fixed (79e30a3)
- **Auto-fixable**: no
- **Where**: order detail, item price
- **Detail**: [ux.md](ux.md)

### [UX] F-UX-005 — Quick search: Enter opens the previous result
- status: fixed (85a601d)
- **Auto-fixable**: yes
- **Where**: palette (Ctrl/⌘ K)
- **Detail**: [ux.md](ux.md)

### [UX] F-UX-006 — After an expired session the typed text is gone, though the message says to submit the form again
- status: fixed (a3ac464)
- **Auto-fixable**: no
- **Where**: any form, checked on a comment and on "Nová zakázka"
- **Detail**: [ux.md](ux.md)

### [UX] F-UX-007 — Bulk status change drops the list filter; the failure gives no reason
- status: fixed (83a3901)
- **Auto-fixable**: no
- **Where**: `/app/orders`, bulk action
- **Detail**: [ux.md](ux.md)

### [UX] F-UX-010 — German headline breaks in the middle of a word on phones
- status: fixed (8c381bb)
- **Auto-fixable**: yes
- **Where**: https://assoluto.eu/ in German, up to 390 px wide
- **Detail**: [ux.md](ux.md)

### [UX] F-UX-011 — Two German text errors
- status: fixed (8c381bb)
- **Auto-fixable**: yes
- **Where**: `/contact` and `/security` in German
- **Detail**: [ux.md](ux.md)

### [UX] F-UX-013 — German contact page promises replies in German, the others do not
- status: fixed (8c381bb)
- **Auto-fixable**: no
- **Where**: `/contact`
- **Detail**: [ux.md](ux.md)

### [UX] F-UX-014 — "Ukázka naživo" disappears from the menu on /self-hosted
- status: fixed (0cb282e)
- **Auto-fixable**: yes
- **Where**: `/self-hosted`; also no demo link on `/dpa`
- **Detail**: [ux.md](ux.md)

### [UX] F-UX-015 — English and German price banner uses only CZK
- status: fixed (0cb282e, 4b54075)
- **Auto-fixable**: no
- **Where**: `/` and `/pricing` in English and German
- **Detail**: [ux.md](ux.md)

### [UX] F-UX-016 — German footer runs the brand name into a link on phones
- status: fixed (0cb282e)
- **Auto-fixable**: yes
- **Where**: marketing footer, German, 375 px
- **Detail**: [ux.md](ux.md)

### [UX] F-UX-017 — An archived customer cannot be chosen in the order filter, and an active filter on it is not shown
- status: fixed (83a3901)
- **Auto-fixable**: yes
- **Where**: `/app/orders?customer=<archived>`
- **Detail**: [ux.md](ux.md)

### [UX] F-UX-018 — Printing an order also prints forms and buttons
- status: fixed (79e30a3, 83a3901)
- **Auto-fixable**: yes
- **Where**: print view of the order detail and the order list
- **Detail**: [ux.md](ux.md)

### [BE] F-BE-003 — The total card never refreshes while pricing an order that has no price yet
- status: fixed (79e30a3)
- **Auto-fixable**: yes
- **Where**: `app/routers/orders.py:1304` and `:1386`
- **Detail**: [backend.md](backend.md)

### [BE] F-BE-004 — Staff confirming from a page that showed no price skips the "quote changed" check
- status: fixed (79e30a3)
- **Auto-fixable**: yes
- **Where**: `app/routers/orders.py:1749` and `:1770-1778` (also `:1889`)
- **Detail**: [backend.md](backend.md)

### [BE] F-BE-005 — Item edits do not lock the order, so simultaneous edits can store a wrong total or change a confirmed order
- status: fixed (79e30a3)
- **Auto-fixable**: yes
- **Where**: `app/routers/orders.py:1321`, `app/services/order_service.py` (`update_item`, `_recompute_quoted_total`)
- **Detail**: [backend.md](backend.md)

### [BE] F-BE-006 — The accounting export page applies filters it does not show
- status: fixed (83a3901)
- **Auto-fixable**: yes
- **Where**: `app/templates/admin/exports.html:20-22` and `:55-61`, `app/routers/exports.py:175`, `app/routers/orders.py:209`
- **Detail**: [backend.md](backend.md)

### [BE] F-BE-007 — The friendly error page hides the reason and tells users to check a form that is not there
- status: fixed (e2eeee9, a3ac464, c6778f2)
- **Auto-fixable**: yes
- **Where**: `app/main.py:508-520` and `:623`
- **Detail**: [backend.md](backend.md)

### [BE] F-BE-008 — The public demo still advertises upload types and sizes it refuses
- status: fixed (79e30a3)
- **Auto-fixable**: yes
- **Where**: `app/templates/orders/detail.html:651` and `:671`, `app/routers/orders.py:913`
- **Detail**: [backend.md](backend.md)

### [BE] F-BE-010 — DXF/DWG files reported as `image/vnd.*` are filed as photos
- status: fixed (79e30a3)
- **Auto-fixable**: yes
- **Where**: `app/services/attachment_service.py:115-123` and `:207`
- **Detail**: [backend.md](backend.md)

### [BE] F-BE-011 — The "archived client" warning disappears after four seconds
- status: fixed (83a3901, 4a69d22)
- **Auto-fixable**: yes
- **Where**: `app/templates/customers/detail.html:51`, `app/static/js/app.js:309`
- **Detail**: [backend.md](backend.md)

### [BE] F-BE-012 — The CSV export omits the requested date that the list now shows and sorts by
- status: fixed (83a3901)
- **Auto-fixable**: yes
- **Where**: `app/routers/orders.py:474-484` and `:522`
- **Detail**: [backend.md](backend.md)

### [BE] F-BE-013 — Several new tests would pass without the behaviour they are named after
- status: fixed (79e30a3, 83a3901)
- **Auto-fixable**: yes
- **Where**: `tests/test_polish_2026_12.py`
- **Detail**: [backend.md](backend.md)

### [SEC] F-SEC-001 — A client contact can add files to an order after it left DRAFT
- status: fixed (79e30a3)
- **Auto-fixable**: yes
- **Where**: `app/routers/attachments.py:97-110` (rule that is not enforced: `app/routers/orders.py:939-947`)
- **Detail**: [security.md](security.md) · also filed as F-BE-009

### [SEC] F-SEC-002 — CSV formula injection in the tenant ZIP export
- status: fixed (90c6b9d, 83a3901)
- **Auto-fixable**: yes
- **Where**: `app/services/tenant_export_service.py:60-66`; same pattern in `app/routers/orders.py:515`
- **Detail**: [security.md](security.md)

### [SEC] F-SEC-003 — Changing the portal password leaves the old password valid at /platform/login
- status: fixed (c6778f2)
- **Auto-fixable**: no
- **Where**: `app/services/auth_service.py:433-462`, `:570-613`; both credentials are created at `app/platform/service.py:336` and `:346`
- **Detail**: [security.md](security.md)

### [SEC] F-SEC-004 — The app role can read the e-mail outbox and rewrite the audit log
- status: fixed (2ff0ed3, d36ed92, 49b75bb); operator: check the grants in production after the migration
- **Auto-fixable**: yes (migration)
- **Where**: `docker/postgres-init.sql:24-25`; `migrations/versions/1010_reliability.py:44`; `migrations/versions/0009_audit_events.py:115`
- **Detail**: [security.md](security.md)

### [SEC] F-SEC-005 — Staff and client invitations can be used as an unthrottled mail relay
- status: fixed (49b75bb)
- **Auto-fixable**: yes
- **Where**: `app/routers/customers.py:356`, `app/routers/tenant_admin.py:184`; unvalidated address at `app/services/auth_service.py:325` and `:385`
- **Detail**: [security.md](security.md)

### [SEC] F-SEC-006 — Platform self-erase counts a never-accepted invitee as "another admin"
- status: fixed (c6778f2)
- **Auto-fixable**: yes
- **Where**: `app/platform/routers/gdpr.py:89-101`
- **Detail**: [security.md](security.md)

### [BIZ] F-BIZ-006 — Editing the price note rewrites the terms shown on orders already confirmed
- status: fixed (79e30a3)
- **Auto-fixable**: yes (store the note with the confirmation)
- **Where**: `app/routers/orders.py:912`, `:1474`; `app/services/pdf_service.py:568`
- **Detail**: [business.md](business.md)

### [BIZ] F-BIZ-007 — From two of the four work queues, the POHODA button always fails and leads to a dead end
- status: fixed (83a3901)
- **Auto-fixable**: yes
- **Where**: `app/routers/exports.py:63-73`, `:147-150`; `app/templates/admin/exports.html`; `app/services/order_service.py:310-329`
- **Detail**: [business.md](business.md) · also filed as F-UX-008

### [BIZ] F-BIZ-008 — "Founding price for good" is not backed by the Terms or by the app
- status: fixed (4a69d22, 0cb282e, f3ab1a9)
- **Auto-fixable**: copy yes; the wording is the operator's decision
- **Where**: `/` and `/pricing` (founding programme), Terms §4, billing dashboard, `docs/sales/pilot-agreement.md`
- **Detail**: [business.md](business.md)

### [BIZ] F-BIZ-009 — Common workshop formats are refused, and the outcome can depend on the browser
- status: fixed (79e30a3)
- **Auto-fixable**: yes
- **Where**: `app/services/attachment_service.py:30-100`; `/`, `/features`, `/pricing`
- **Detail**: [business.md](business.md) · also filed as F-UX-009

### [BIZ] F-BIZ-010 — Backup, DPA and deletion statements still disagree between pages
- status: fixed (0cb282e, 6565f53)
- **Auto-fixable**: yes (copy)
- **Where**: Terms §7 and §8, homepage FAQ, `/pricing`, `/privacy`, `/security`, `/dpa`
- **Detail**: [business.md](business.md) · also filed as F-UX-012

### [BIZ] F-BIZ-011 — Privacy promises log deletion after 90 and 14 days; the code deletes by size
- status: fixed (deb00c3) by correcting the text
- **Auto-fixable**: yes (copy)
- **Where**: `app/templates/www/privacy.html:90`, `:93`; `docker-compose.prod.yml:33-38`; `app/routers/public.py:253`
- **Detail**: [business.md](business.md)

### [BIZ] F-BIZ-012 — Pricing sells the POHODA export; the homepage FAQ says CSV only; no real import has been tried
- status: fixed (0cb282e) in the text; operator: a trial import into real accounting software is still missing
- **Auto-fixable**: yes (copy); the trial import needs a pilot
- **Where**: `/pricing` ("Export zakázek do Pohody (XML) — předejte hotové zakázky do účetnictví"), `app/templates/www/_home_faq.html`, ROADMAP N1
- **Detail**: [business.md](business.md) · also filed as F-UX-012

### [BIZ] F-BIZ-013 — Replies to order e-mails go to Assoluto, not to the supplier
- status: fixed (49b75bb)
- **Auto-fixable**: yes
- **Where**: `app/email/sender.py:145-150`, `app/routers/www.py:240-265`
- **Detail**: [business.md](business.md)

### [BIZ] F-BIZ-014 — Homepage still carries invented-looking quotes and unmeasured numbers
- status: fixed (0cb282e)
- **Auto-fixable**: yes
- **Where**: `app/templates/www/index.html:85-125`, comparison section, `_home_faq.html`
- **Detail**: [business.md](business.md)

### [BIZ] F-BIZ-015 — The Terms do not say Assoluto stands outside the contract between supplier and customer
- status: fixed (f3ab1a9, 644ca0f); a lawyer has not seen the text
- **Auto-fixable**: no
- **Where**: Terms §2, §3, §10
- **Detail**: [business.md](business.md)

### [BIZ] F-BIZ-016 — Small legal wording leftovers
- status: fixed (deb00c3, f3ab1a9)
- **Auto-fixable**: yes
- **Where**: Terms §5, Privacy §5
- **Detail**: [business.md](business.md)

### [LIVE] F-LIVE-002 — Anonymous form posts can slow the whole service
- status: fixed (2ff0ed3, e2eeee9)
- **Auto-fixable**: yes
- **Where**: starlette 1.0.0 (PYSEC-2026-249), `app/main.py:340`, `app/security/body_limit.py`
- **Detail**: [live.md](live.md)

### [LIVE] F-LIVE-003 — No alert when a dependency becomes vulnerable
- status: fixed (80c3060) with a daily check; operator: Dependabot alerts are still off
- **Auto-fixable**: partly (CI step yes, repository setting no)
- **Where**: GitHub repository settings, `.github/workflows/`
- **Detail**: [live.md](live.md)

### [LIVE] F-LIVE-006 — Customers see prices while the supplier is still typing them
- status: manual (79e30a3 adds a notice for staff; whether to hide prices until the quote is sent is the operator's decision)
- **Auto-fixable**: no
- **Where**: `app/templates/orders/_total_card.html:40-48`, `app/templates/orders/detail.html`
- **Detail**: [live.md](live.md)

## P3 — minor

### [SEC] F-SEC-007 — The public demo guard fails open on a database error
- status: fixed (49b75bb)
- **Auto-fixable**: yes
- **Where**: `app/demo/guard.py:372-376`, `:151-155`
- **Detail**: [security.md](security.md)

### [SEC] F-SEC-008 — Platform login reveals whether an account exists
- status: fixed (c6778f2, a3ac464)
- **Auto-fixable**: yes
- **Where**: `app/platform/service.py:99-106`
- **Detail**: [security.md](security.md)

### [SEC] F-SEC-009 — A client admin can learn that an address belongs to another client of the supplier
- status: fixed (49b75bb)
- **Auto-fixable**: no
- **Where**: `app/routers/customer_team.py:120-121`; constraint at `app/models/customer.py:81`
- **Detail**: [security.md](security.md)

### [SEC] F-SEC-010 — Arbitrary text can be shown as a system message via `?error=` / `?notice=` (persisted)
- status: fixed (4a69d22) on the billing pages; elsewhere plain text stays, as the finding suggested
- **Auto-fixable**: no
- **Where**: `app/templates/_flash.html:9`, `:17`; most sensitive on `app/platform/routers/billing.py:311-312` and `:739-740`
- **Detail**: [security.md](security.md)

### [SEC] F-SEC-011 — Creating a tenant links a pre-existing, possibly unverified identity
- status: fixed (c6778f2)
- **Auto-fixable**: yes
- **Where**: `app/platform/service.py:83-85`, called from `app/platform/service.py:342` for `app/platform/routers/platform_admin.py:141`
- **Detail**: [security.md](security.md)

### [SEC] F-SEC-012 — Build and deploy accept unverified inputs
- status: fixed (80c3060)
- **Auto-fixable**: yes (Dockerfile part)
- **Where**: `Dockerfile:51`, `Dockerfile:40` and `:71`; `.github/workflows/deploy-production.yml:158`
- **Detail**: [security.md](security.md)

### [SEC] F-SEC-013 — The legacy rclone backup path can still ship plaintext dumps (old SEC-4, persisted, reduced)
- status: fixed (80c3060)
- **Auto-fixable**: yes
- **Where**: `scripts/backup.sh:97`
- **Detail**: [security.md](security.md)

### [LIVE] F-LIVE-004 — Login is limited per IP address only
- status: fixed (a3ac464, bf4dd31)
- **Auto-fixable**: yes
- **Where**: `app/routers/public.py:215`
- **Detail**: [live.md](live.md)

### [LIVE] F-LIVE-005 — The upload block list misses files it means to stop
- status: fixed (79e30a3)
- **Auto-fixable**: yes
- **Where**: `app/services/attachment_service.py:52`
- **Detail**: [live.md](live.md)

## Comparison with previous runs

- **Resolved** (business, in code or copy): BIZ-01 to BIZ-06, BIZ-08 to BIZ-10, MKT-1, MKT-2, MKT-10.
- **Persisted**: message text injection via the URL (F-SEC-010), remainder of SEC-4 (F-SEC-013), Team A review items A-8
  (F-BE-005) and A-14 (F-BE-008), A-3 half fixed (F-BE-006), Reply-To from BIZ-11 (F-BIZ-013), MKT-3 (no trial
  import into POHODA or Money S3).
- **Regressed by the December release**: F-BE-002, introduced by the fix for A-7.
- **Older bugs earlier audits missed**: F-UX-001, F-BE-001, F-UX-003, F-SEC-003.

## Not verified

- Production behind the login, its database, environment and logs. Production got GET/HEAD requests only.
- Exploitation of the library vulnerabilities; only that the vulnerable decoders are reachable.
- F-SEC-004: not reproduced locally; depends on how the production database role was created. Check with
  `SELECT has_table_privilege('portal_app','email_outbox','SELECT'), has_table_privilege('portal_app','audit_events','DELETE');`
- F-BE-002 on the real order page (reproduced on a mock with the real scripts).
- Import into a real POHODA or Money S3; Safari, Firefox and physical iPhone/iPad; legal conclusions (need a lawyer).

## Status legend

`open` → `fixed`, `wontfix` or `manual` (operator action).
