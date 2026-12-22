# UX / functional E2E — run 2026-12-22-1701

**Tip:** `1b1db92`. **Browser:** system Chrome, sandbox on, via Playwright.
Part 1 ran on production, read-only (no form submitted, no login). Part 2 ran on
the local server, tenant `dilna` (fictional data).

**Counts:** P0 1 · P1 2 · P2 15. "Reproduced" says how often each defect was seen.
None of the P0/P1 items is a regression of the December release. They are older and
were not caught by earlier runs.

## Findings

### F-UX-001 — Signing out or changing the password on one device locks every other device out with an endless redirect
- **Where**: tenant portal, every page including `/auth/login`; both roles
- **Severity**: P0
- **Auto-fixable**: yes
- **Description**: `POST /auth/logout`, a password change and archiving a customer all bump `session_version`. Another device still holding the old cookie then gets `ERR_TOO_MANY_REDIRECTS` on `/app`, `/`, `/auth/login` and `/auth/password-reset`, so the user cannot even reach the login form. Cause: `login_form` accepts any cookie with a valid signature and tenant (`read_session_for_tenant`), while `get_current_principal` also rejects an outdated `session_version` or an inactive account; each sends the visitor to the other and nobody deletes the cookie. It lasts until the user clears cookies or the cookie expires (14 days). Everyday trigger: sign out on the office PC, open the portal on the phone. After a customer is un-archived, its contacts' old sessions still loop.
- **Suggested fix**: `app/routers/public.py:160`, `:189`, `:722` — redirect only when `get_current_principal` returns a principal. Otherwise render the page and call `clear_session`. Alternatively also clear the cookie in the 401 handler (`app/main.py`, `http_exception_handler`). Add tests: two clients, one logs out / changes password / is archived, the other must get 200 on `/auth/login`. CLAUDE.md §13 needs the same addition.
- **Evidence**: `ux-evidence/password-change-other-device-loop.png`, `ux-evidence/archived-contact-redirect-loop.png`; trace `303 /app -> /auth/login?next=/app -> 303 /app …` without `Set-Cookie`. Reproduced: logout 2x (contact, staff), password change 2x (same contact), archived customer 2x. Not tried on production (no logins); it runs the same commit. Deactivated staff and admin resets share the code path but were not run (`unverified`).

### F-UX-002 — Item autosave stores a half-typed price and shows "Uloženo"
- **Where**: order detail, items table (`/app/orders/{id}`), pricing step
- **Severity**: P1
- **Auto-fixable**: no
- **Description**: Change the quantity or note, then Tab to the price in the same row and type. The autosave of the first field fires 500 ms later, sends the whole row including the unfinished price, and replaces the row. Typing `1234.50` was stored as `12.00`, `123.00` or `1234.00` depending on typing speed; focus and the remaining keystrokes are lost, and the row shows a green "Uloženo". The wrong price can go straight into the quote. Editing only the price, or moving to another row, works.
- **Suggested fix**: `app/templates/orders/_item_row.html:28-35`. Send only the changed field, and do not replace a row whose input has focus or an uncommitted value (update line total, status and total card instead). The server already treats missing fields as unchanged (`app/routers/orders.py`, `orders_patch_item`). Add a browser test that types across two fields.
- **Evidence**: `ux-evidence/autosave-truncated-price.png`; payload `note=nerez%201&quantity=5&unit_price=12` while the user was typing `1234.50`. Reproduced 8 of 8 (6x quantity then price at 120/180/250 ms per key, 2x note then price); wrong value persisted after reload. Present since `72569f3` (2026-04-21).

### F-UX-003 — Editing only a note in an older tab puts the old price back
- **Where**: order detail, two tabs or two colleagues on the same item
- **Severity**: P1
- **Auto-fixable**: no
- **Description**: Every autosave sends quantity, price and note together. Tab A changes the price from 100 to 333; tab B, loaded earlier, edits only the note, and the price returns to 100. The amber hint in tab B says the order was changed elsewhere and to reload to see the current total, but not that it has just overwritten the colleague's price. It needs two people (or tabs) on the same row, so it is rarer than F-UX-002, but it silently changes money.
- **Suggested fix**: the same single-field PATCH as F-UX-002 fixes the note case. For edits of the same field, send the previously rendered value and answer 409 when it differs.
- **Evidence**: reproduced 2x (222 → 100, 333 → 100), checked by reloading tab A.

### F-UX-004 — Clearing a price says "Uloženo" but keeps the old price
- **Where**: order detail, item price
- **Severity**: P2
- **Auto-fixable**: no
- **Description**: `REVIEW_TEAM_A.md` notes that autosave cannot delete a price. The UI however confirms the deletion as saved while the old number reappears. The only way to remove a price is to delete the item.
- **Suggested fix**: `app/routers/orders.py`, `orders_patch_item` — accept an empty submitted `unit_price` as "no price", or return a row error saying that a price cannot be cleared.
- **Evidence**: reproduced 2x; field back at `100.50`, row shows "Uloženo".

### F-UX-005 — Quick search: Enter opens the previous result
- **Where**: palette (Ctrl/⌘ K)
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: Enter opens the first listed result even when the list still belongs to the previous query. Searching `2026-000142`, then typing `2026-000144` and pressing Enter at once opened order 142.
- **Suggested fix**: `app/static/js/palette.js`, Enter branch — remember the query the results belong to; if it differs from the input, wait for the swap and then open the first result.
- **Evidence**: reproduced 2x at 30 ms per key.

### F-UX-006 — After an expired session the typed text is gone, though the message says to submit the form again
- **Where**: any form, checked on a comment and on "Nová zakázka"
- **Severity**: P2
- **Auto-fixable**: no
- **Description**: The December redirect works and returns to the right page and filter. The message "Přihlaste se a odešlete formulář znovu" suggests the form is still filled in, but the comment is empty.
- **Suggested fix**: keep long text fields in `sessionStorage` on submit and restore them, or change the text to say the content must be entered again.
- **Evidence**: comment text empty after login, 2x.

### F-UX-007 — Bulk status change drops the list filter; the failure gives no reason
- **Where**: `/app/orders`, bulk action
- **Severity**: P2
- **Auto-fixable**: no
- **Description**: After a bulk change from `?status=in_production` the user lands on the unfiltered list and has to filter again for the next batch. The partial-failure message names the order but not the cause (missing price). For one order the Czech text reads "1 zakázek převedeno".
- **Suggested fix**: `app/routers/orders.py`, `orders_bulk_transition` — redirect back to a validated list query; add the reason per order; use `ngettext` for the count.
- **Evidence**: landed on `/app/orders` with "1 zakázek převedeno." (seen once; the redirect target is hard-coded). Partial-failure message seen 2x.

### F-UX-008 — POHODA export from a quote queue says no orders match while the list shows four
- **Where**: `/app/orders?queue=stale_quotes` → "Export do POHODY"
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: Without a status filter the export takes only confirmed and later orders. From "Nabídky čekající na zákazníka" or "Odesláno, čeká na nabídku" the result is therefore always empty, and the message "Zvoleným filtrům neodpovídají žádné zakázky" contradicts the list. The rule is only in the button's tooltip, which phones do not show.
- **Suggested fix**: `app/routers/exports.py:223`, `:247` — when no status was chosen, say that only confirmed and later orders are exported.
- **Evidence**: `ux-evidence/pohoda-from-queue.png`; seen 2x for `stale_quotes`, once for `awaiting_quote`.

### F-UX-009 — HEIC photos are refused
- **Where**: attachment upload, "fotka z dílny"
- **Severity**: P2
- **Auto-fixable**: no
- **Description**: HEIC is the iPhone camera's default format and the upload refuses it, with a clear message. Safari often converts to JPEG when picking from the photo library, but files sent from the Files app or a computer stay HEIC. The effect on a real iPhone is `unverified`.
- **Suggested fix**: accept `image/heic` / `image/heif` as a file without thumbnail (`app/services/attachment_service.py:30`), or name HEIC in the message.
- **Evidence**: `foto.heic` refused 2x.

### F-UX-010 — German headline breaks in the middle of a word on phones
- **Where**: https://assoluto.eu/ in German, up to 390 px wide
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: The main headline reads "Buchhaltungssoftwa / re, nicht an ihrer Stelle." without a hyphen. It is the first thing a German prospect sees on a phone.
- **Suggested fix**: `app/templates/www/index.html:32` — add `hyphens-auto` or a smaller size below `sm`, or put a soft hyphen in the German translation ("Buchhaltungs&shy;software").
- **Evidence**: `ux-evidence/prod-home-de-375-hero.png`; splits at 320, 360, 375 and 390 px, fits at 414 px.

### F-UX-011 — Two German text errors
- **Where**: `/contact` and `/security` in German
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: The message label shows two asterisks ("Ihre Nachricht * *"). The first paragraph on `/security` starts with a lower-case "das Portal jedes Lieferanten …".
- **Suggested fix**: `app/locale/de/LC_MESSAGES/messages.po:6452` remove " *"; `:9026` "Das Portal".
- **Evidence**: `ux-evidence/prod-contact-de-375.png`, `ux-evidence/prod-security-de-375.png`.

### F-UX-012 — Marketing pages contradict each other on POHODA, DPA and backups
- **Where**: home FAQ, `/pricing`, `/security`, `/terms`
- **Severity**: P2
- **Auto-fixable**: no
- **Description**: (a) The home FAQ on Pohoda / Money S3 mentions only CSV, while `/pricing` offers a POHODA XML export and the app exports both. This undersells a deciding feature. (b) `/pricing` says "DPA na vyžádání", yet the DPA is public in the footer. (c) The home FAQ says backups are kept 14 days and `/terms` says the same; `/security`, `/privacy` and `/dpa` add 180 days in a second location. A customer asking about deletion gets two answers.
- **Suggested fix**: `app/templates/www/_home_faq.html:19`, `:24`, `:26`; `app/templates/www/pricing.html:84`; `app/templates/www/terms.html:139` (legal text, owner's decision).
- **Evidence**: texts read on production on 2026-12-22.

### F-UX-013 — German contact page promises replies in German, the others do not
- **Where**: `/contact`
- **Severity**: P2
- **Auto-fixable**: no
- **Description**: The German text says "auf Tschechisch, Englisch oder Deutsch". The Czech and English versions say Czech or English only.
- **Suggested fix**: decide which is true, then align `app/locale/de/LC_MESSAGES/messages.po:6435` or the source text.
- **Evidence**: comparison of the three language versions on production.

### F-UX-014 — "Ukázka naživo" disappears from the menu on /self-hosted
- **Where**: `/self-hosted`; also no demo link on `/dpa`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: The live-demo link is in the menu of the home, pricing, features, security and contact pages, but not here.
- **Suggested fix**: `app/routers/www.py:133` — pass `marketing_context(settings)` as the other pages do.
- **Evidence**: 0 demo links on `/self-hosted`, 2–3 on the others; checked 2x.

### F-UX-015 — English and German price banner uses only CZK
- **Where**: `/` and `/pricing` in English and German
- **Severity**: P2
- **Auto-fixable**: no
- **Description**: The plan cards lead with 59 € / 119 €. The early-access banner above them and the founding offer quote only CZK, so a German visitor cannot compare them or learn the founding price in euros.
- **Suggested fix**: show the EUR amount first in `en` / `de`; the founding price in EUR needs the owner's decision.
- **Evidence**: "Danach kostet Starter 1 490 CZK / Monat" above "59 € pro Monat".

### F-UX-016 — German footer runs the brand name into a link on phones
- **Where**: marketing footer, German, 375 px
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: "Assoluto" and "Auftragsverarbeitung" touch and read as "AssolutoAuftragsverarbeitung".
- **Suggested fix**: footer row in `app/templates/base.html:146` — add a gap or stack it below `sm`.
- **Evidence**: seen in full-page captures of `/security`, `/contact` and `/self-hosted`.

### F-UX-017 — An archived customer cannot be chosen in the order filter, and an active filter on it is not shown
- **Where**: `/app/orders?customer=<archived>`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: The list shows the archived customer's 11 orders, but the select says "Všichni zákazníci". Pressing "Filtrovat" would silently drop the filter.
- **Suggested fix**: `app/routers/orders.py`, `orders_index` — add the currently filtered customer to `customers` when it is archived (marked as archived).
- **Evidence**: seen once in the browser; matches the code (`list_customers` returns active customers only).

### F-UX-018 — Printing an order also prints forms and buttons
- **Where**: print view of the order detail and the order list
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: Header and menu are hidden as intended. The filter row, "Nová zakázka", the upload form, the empty comment box and the delete links are still printed.
- **Suggested fix**: add `print:hidden` to the filter form, action buttons, upload and comment forms.
- **Evidence**: print-media captures of both pages, one run each.

## Walkthrough log

**Part 1 — production, read-only**
- 144 visits: `/`, `/pricing`, `/features`, `/security`, `/self-hosted`, `/contact`, `/platform/signup`, `/platform/login` × cs/en/de × 375/768/1280 px × light/dark. All 200, no horizontal overflow, no console or network errors, right `lang`, no placeholder leaks, no broken images. Low contrast only on decorative marks (ticks, separators).
- `/terms`, `/privacy`, `/cookies`, `/dpa`, `/imprint`, `/healthz`, `/readyz`, `sitemap.xml`, `robots.txt`, `security.txt`: 200.
- Signup, contact, login: Tab order follows the layout, every focused element shows a ring, the honeypot is off-screen, `aria-hidden` and not reachable by Tab, autocomplete values are right. Mobile menu opens. Nothing was submitted.

**Part 2 — local, `dilna`, both roles — passed**
- Contact: new order, catalogue item (name, unit, price pre-filled), free-text item, PDF / STL / ZIP accepted, `.exe` and `.zip.exe` refused, empty file refused, 51 MB file stopped before any request was sent, submit.
- Staff: price by autosave, header total and hidden `expected_total` follow, negative and zero quantity refused at the row, quote, warning before quoting unpriced items.
- Contact sees "Potvrzujete 3 353 Kč" with the price note. When staff changed the price meanwhile, confirmation was refused with an explanation and the new total; the second confirmation passed.
- Confirmed → in production → staff photo with thumbnail → ready → delivered; the contact sees the photo and has no upload form.
- Two tabs: stale-total hint shown, total not taken over; late autosave gives 409 at the row; late "add item" gives a flash, not JSON.
- Offline autosave: row marked "Neuloženo", typed value kept, next edit after reconnecting saved.
- Expired session (cookie deleted): comment, new order and bulk change go to login with an explanation and back to the same page and filter; autosave shows "Neuloženo".
- Archived customer: edit keeps the customer, "Objednat znovu" disabled with the reason, name kept in the list; reorder works after un-archiving. Fresh login of an archived contact shows "Účet je deaktivován."
- Bulk partial failure: red message with the order number, still there after 5 s, gone after reload.
- 15 filter / queue / sort combinations: CSV always contains exactly the listed orders; POHODA exactly the confirmed-and-later ones (or the chosen status). CSV ignores the chosen sort order.
- Flash messages leave the URL and do not repeat on reload. PDF without prices shows "—" and a note. Over-long description gives a message. Internal comment hidden from the contact. 403, 404 and 422 pages are readable.
- 225 page visits (staff 18 pages, contact 7; cs/en/de; 375/768/1280 px; light and dark): no overflow, no console errors, no untranslated strings found. Card lists, drawer (all targets at least 44 px, Esc closes it), filters, bulk bar, phone palette and focus rings on list and detail are fine.

**Not tested**
- Production signed-in area and platform admin (no logins). Real iPhone / iPad, Safari, Firefox.
- Invitation acceptance and password-reset e-mail links; content of the e-mails (only their arrival was seen).
- Import of the XML into POHODA itself. Upload over a slow network.
- One seeded contact (`technolog@fiktivni…`) could not log in with the supplied password (401 three times); cause not investigated.

**Test data left in `dilna`:** orders 2026-000144 to 2026-000146; 000142 and 000140 moved to quoted, 000134 to ready. The customer was un-archived and the changed password set back.
