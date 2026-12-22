# Backend audit — run 2026-12-22-1701

Scope: `git diff bef382f3..main` at `1b1db92` (Python, `app.js`, `palette.js`,
templates, `css-fresh.yml`, tests). No SSH, no production access, no pytest
against Postgres, as the brief requires.

**Counts: P0 0 · P1 2 · P2 11.**

How things were checked:

- *Browser*: system Chrome (sandbox on) against a local mock that serves the
  repo's real `htmx.min.js` (2.0.4) and `app.js`, with the row attributes copied
  from `_item_row.html` and the form parameters declared as in
  `orders_patch_item`. The real route and database were not used.
- *Snippet*: DB-free Python in the project venv.
- *Reading*: code only. Marked as such on each finding.

## Hygiene baselines

| Check | Result |
|---|---|
| `ruff check .` | clean |
| `ruff format --check .` | 331 files, clean |
| `mypy app/` | 0 errors, 118 files (2026-10-03 had 1; no regression) |
| `pytest --collect-only` | 1172 tests; the run itself is the orchestrator's |
| `css-fresh.yml` | last 5 runs green (`gh run list`) |
| Migrations | none in scope; every revision has a `downgrade` |

## P1

### F-BE-001 — Typing a price after changing the quantity saves a truncated price, marked "Saved"
- **Where**: `app/templates/orders/_item_row.html:28-34` (`change delay:500ms`, `hx-include="closest tr"`, `hx-swap="outerHTML"`)
- **Severity**: P1
- **Auto-fixable**: no (changes how the row is swapped; needs a browser check)
- **Status**: new finding. The mechanism predates the 60-day window, but the December work rebuilt this flow to "never fail silently" and did not catch it.
- **Description**: Leaving the quantity field starts a 500 ms timer. When it fires, the request carries the whole row, including the half-typed price. The response then replaces the whole `<tr>`: focus is lost (the inputs have no `id`, so htmx cannot restore it) and the remaining keystrokes go nowhere. The row shows the truncated price with a green "Saved". Quantity → Tab → price is the natural way to quote a line, and a fast server does not help. The total card and `expected_total` follow the wrong price, so LOGIC-2 does not catch it.
- **Suggested fix**: Stop replacing the inputs. Use `hx-swap="none"` and return the line total, the message/tick and the total card as out-of-band fragments. The row then stays in the DOM, focus survives, and the final `change` event sends the complete price. This also fixes F-BE-002.
- **Evidence**: Browser. Typed `1234.50` after changing the quantity from 1 to 2:

  | Server latency | Typing speed | Price stored | Shown as |
  |---|---|---|---|
  | 80 ms | 120 ms/key | 1234.00 | Saved |
  | 80 ms | 250 ms/key | 12.00 | Saved |
  | 200 ms | 150 ms/key | 1234.00 | Saved |
  | 800 ms | 180 ms/key | 123.00 | Saved |

  Only one request was sent each time.

### F-BE-002 — The new autosave queue can stall: another row's edit is never sent and shows no error
- **Where**: `app/templates/orders/_item_row.html:30` (`hx-sync="closest tbody:queue all"`, added in `a3f6c14` as the fix for A-7)
- **Severity**: P1
- **Auto-fixable**: no (same fix as F-BE-001)
- **Status**: regression from the A-7 fix.
- **Description**: All rows now share one queue. If row 1 is edited again while its first save is in flight, that second save is queued from the old `<tr>`. The first response replaces that `<tr>`, and htmx silently returns when it reaches a request from a detached element. Because no request was sent, nothing triggers the next queue entry, so row 2's save waits until some later autosave completes. If the user leaves the page, it is lost. Row 2 keeps the typed price with neither "Saved" nor an error. Row 1 drops its second edit and still says "Saved". It needs a response slower than about 500 ms, i.e. a phone on workshop mobile data, which is the case A-7 was written for.
- **Suggested fix**: As F-BE-001: when the `<tr>` is never replaced, no queued request can become detached. Do not simply remove `hx-sync`; that brings back A-7's false "changed elsewhere" message.
- **Evidence**: Browser, 800 ms latency; row 1 price, row 1 quantity, then row 2 price:

  | | Requests sent | Row 2 on server | Row 2 on screen |
  |---|---|---|---|
  | with `hx-sync` (main) | 1 | 200.00 (old) | 220, no tick, no error |
  | without `hx-sync` | 2 | 220.00 | 220.00, Saved |

  In `htmx.min.js`, `de()` starts with `if(!le(r)){oe(s);return e}`, and the queue advances only from a finished request.

## P2

### F-BE-003 — The total card never refreshes while pricing an order that has no price yet
- **Where**: `app/routers/orders.py:1304` and `:1386`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: For an unpriced order the page sends `page_expected_total=""`. FastAPI turns an empty optional form field into `None`, so `page_in_sync` is false and the card is not sent. The page keeps sending `""`, so pricing every line of a new enquiry leaves the header at "—" with "Some items have no price yet" until reload, and no hint appears. This is the main quoting case for the W1-3 feature. `tenant_admin.py` already works around the same FastAPI behaviour for `price_note`.
- **Suggested fix**: Read the raw value: `raw = (await request.form()).get("page_expected_total")`, and treat `""` as "rendered unpriced". Add a test that prices the first item of an unpriced order.
- **Evidence**: Snippet on FastAPI 0.142.2: posting `""` gives `None`. Browser: request had raw `''`, parsed `None`; server total became 100.00, card and confirm field stayed empty.

### F-BE-004 — Staff confirming from a page that showed no price skips the "quote changed" check
- **Where**: `app/routers/orders.py:1749` and `:1770-1778` (also `:1889`)
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: Same cause as F-BE-003. `_parse_expected_total` documents `""` as "rendered unpriced", but the route receives `None`, which for staff means "do not compare". Scenario: A opens an unpriced enquiry; B prices it at 48 000; A clicks Confirmed on the old page. The order is confirmed and `confirmed_total` is stamped with an amount A never saw. Contacts are not affected: for them a missing value is refused.
- **Suggested fix**: Check whether the field is present in the form and pass its raw value to `_parse_expected_total`. Test: staff posts `expected_total=""` to an order that has since been priced and gets the "quote has changed" error.
- **Evidence**: Reading, plus the snippet above. No existing test posts an empty `expected_total`. Not run against the real route.

### F-BE-005 — Item edits do not lock the order, so simultaneous edits can store a wrong total or change a confirmed order
- **Where**: `app/routers/orders.py:1321`, `app/services/order_service.py` (`update_item`, `_recompute_quoted_total`)
- **Severity**: P2
- **Auto-fixable**: yes
- **Status**: persisted (A-8). It was neither fixed nor listed under known limits, and the impact is wider than A-8 states.
- **Description**: Only `transition_order` locks the order row. (1) Two colleagues saving different lines together each sum without the other's uncommitted change, so the later commit stores a `quoted_total` missing one edit. The list, CSV and header stay wrong until the next recompute. (2) An autosave that read QUOTED just before the customer's confirmation commits can still change a line of the confirmed order; `confirmed_total` keeps the agreed amount. (3) As A-8 says, both saves can count as "in sync" and refresh `expected_total` with a colleague's change.
- **Suggested fix**: `SELECT … FOR UPDATE` on the order plus `db.refresh(order)` at the start of `add_item`, `update_item` and `remove_item`, as `transition_order` does. Compute `total_before` after the lock.
- **Evidence**: Reading. Not reproduced (needs two concurrent Postgres sessions).

### F-BE-006 — The accounting export page applies filters it does not show
- **Where**: `app/templates/admin/exports.html:20-22` and `:55-61`, `app/routers/exports.py:175`, `app/routers/orders.py:209`
- **Severity**: P2
- **Auto-fixable**: yes
- **Status**: A-3 half fixed: `queue` is now carried over, but the visible line A-3 asked for is missing.
- **Description**: (1) `queue`, `q` and `assigned` are hidden inputs with no text on the page. Exporting to POHODA from "Overdue" with no match lands here; the admin then picks last month and all statuses and gets either "No orders match" or a file holding only overdue orders. The accountant receives an incomplete file with no warning. (2) The opposite happens with an archived client: "All orders of this client" opens the list with that client's id, but the selects on the list and export page contain active clients only. The page shows "All clients", and resubmitting drops the filter and covers everyone.
- **Suggested fix**: Show active hidden filters as text with a "Remove" link. Add the currently filtered archived client to both selects, as `_render_edit_form` already does.
- **Evidence**: Reading. `test_exports_page_keeps_the_queue` checks only that the hidden input exists.

### F-BE-007 — The friendly error page hides the reason and tells users to check a form that is not there
- **Where**: `app/main.py:508-520` and `:623`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: Every 400 becomes "Check the form and try again"; the specific `detail` is neither shown nor logged by the handler. Reachable cases: an admin who clicks Deactivate on their own row, or changes their own role to Operator (`tenant_admin.py:275`, `:411`); a tenant switch opened after its 60 s token expired (`platform_auth.py:574`), where "Back" leads to `/`; a platform admin requesting support access from a stale page after the tenant was deactivated (`platform_admin.py:831`, "reactivate first"). Previously these showed raw JSON, which was ugly but named the cause.
- **Suggested fix**: Redirect these with translated flashes, as the neighbouring last-admin guard does. Log `exc.detail` in `_friendly_error_response`.
- **Evidence**: Reading. `admin/users.html:69` and `admin/user_edit.html` do not exclude the signed-in admin. No lost header was found: the only `HTTPException` with headers is a 403, handled earlier.

### F-BE-008 — The public demo still advertises upload types and sizes it refuses
- **Where**: `app/templates/orders/detail.html:651` and `:671`, `app/routers/orders.py:913`
- **Severity**: P2
- **Auto-fixable**: yes
- **Status**: persisted (A-14); not listed in CHANGES.md.
- **Description**: The hint and the browser size check use the normal limits and list STEP, STL, XLSX and ZIP. The demo accepts only images and PDF up to 2 MB, so a prospect who tries a STEP drawing is refused after uploading.
- **Suggested fix**: When `request.state.public_demo` is set, pass 2 MB and a hint naming images and PDF.
- **Evidence**: Reading; `app/demo/guard.py:186-229` is the actual rule. The refusal itself is a readable flash.

### F-BE-009 — "Clients upload only to drafts" is enforced only by hiding the form
- **Where**: `app/routers/attachments.py:84-134`; rule stated in `app/routers/orders.py:939`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: The upload route checks `can_upload_files` but never the order status. A client with a draft page still open after the order was quoted or confirmed can add a drawing to the agreed order, and cannot delete it afterwards. Staff can likewise upload to a cancelled order. The gap is older than this release, but the release is where the rule was written down.
- **Suggested fix**: Apply the same status rule in `upload_attachment` and refuse with a flash. Test by posting, not by looking for the form.
- **Evidence**: Reading the whole handler and `create_attachment_row`. `test_contact_upload_form_still_only_on_drafts` checks HTML only.

### F-BE-010 — DXF/DWG files reported as `image/vnd.*` are filed as photos
- **Where**: `app/services/attachment_service.py:115-123` and `:207`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: `_detect_kind` tests `image/` before the CAD extensions, and receives the browser's raw type rather than the stored one. A drawing sent as `image/vnd.dxf` gets the "IMG" badge and a pointless thumbnail attempt that logs a warning. The A-10 fix changed the stored type but not `kind`.
- **Suggested fix**: Check CAD extensions first and pass `stored_content_type(...)`.
- **Evidence**: Snippet: `image/vnd.dxf` + `a.dxf` → `photo`; `image/svg+xml` + `evil.stl` → `photo`, stored as `application/octet-stream`; `application/octet-stream` + `a.dxf` → `drawing`.

### F-BE-011 — The "archived client" warning disappears after four seconds
- **Where**: `app/templates/customers/detail.html:51`, `app/static/js/app.js:309`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: The script removes every `role="status"` element without `data-persistent`. This banner explains why the client's contacts cannot sign in, and it lacks the attribute. `app/templates/platform/billing/dashboard.html:29` has the same pattern and is worse: the "we invoice by bank transfer, write to us" box and its e-mail button vanish while a customer who wants to pay is reading them. Older than this release.
- **Suggested fix**: Add `data-persistent` to both.
- **Evidence**: Reading the selector and a grep of `role="status"` across templates.

### F-BE-012 — The CSV export omits the requested date that the list now shows and sorts by
- **Where**: `app/routers/orders.py:474-484` and `:522`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: The list falls back to the requested date when nothing is promised; the CSV has only "Promised delivery at". For new enquiries the planner sees a date on screen and an empty cell in the file. The POHODA/Money export already uses the fallback (`accounting_export.py:662`).
- **Suggested fix**: Add a separate "Requested delivery" column at the end, so existing column positions stay put.
- **Evidence**: Reading.

### F-BE-013 — Several new tests would pass without the behaviour they are named after
- **Where**: `tests/test_polish_2026_12.py`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**:
  - `test_autosave_refreshes_the_total_card_out_of_band` covers only an already priced order, so F-BE-003 passed.
  - No automated test runs the htmx queue or focus behaviour (F-BE-001/002); the "16/16" browser run was manual.
  - `test_archived_marker_is_not_the_audit_verb` asserts only that a word is absent; it passes if the marker is missing entirely.
  - POHODA and Money exports with `queue` have no test of their contents (noted in A-17, still open).
  - `test_order_again_for_an_archived_client…` does not check that no new order was created.
  - `test_due_sort…` never has both dates on one order, so "promised wins over requested" is untested.
- **Suggested fix**: Add those assertions, plus one small browser test for the item row.
- **Evidence**: Reading each test against the code it covers.

## Checked and found clean

- **LOGIC-2 through the card refresh**: apart from the race in F-BE-005, the card is sent only when the page's total equals the server's, and it shows the same number it puts in the confirm form. Formatting matches on both sides (`f"{Decimal:.2f}"`). Rejected saves carry no card.
- **Status change between render and save**: returns 409 with the row and its error, and the script swaps it in.
- **Error handler callers**: htmx, `fetch` and the Stripe webhook keep JSON. Forms that return their own 400 page never reach the handler. Only non-GET requests on `/app/orders/{id}/…` become a 303, and the target is a GET page, so no loop.
- **Expired session POST**: `next` comes only from a same-host Referer.
- **Queue filter**: list, CSV, POHODA and Money all use `build_orders_query` with the same stale-quote days. Contacts' `queue` is ignored in both list and CSV. POHODA/Money still limit to confirmed and later by default, as the button says.
- **Due sort**: the `coalesce` cannot use `ix_orders_tenant_id_promised_delivery_at`, but the earlier sort began with a `CASE` and could not either. Overdue, the work queues, SLA and the demo landing use the promised date only, consistently.
- **Pagination**: ties fall back to `created_at` with no `id` tiebreaker; this only matters for rows created in one transaction (seed). Unchanged.
- **Archived client**: edit keeps the owner, a move to an archived client is refused, reorder is refused before any write, bulk moves send its contacts no mail.
- **Commit before background tasks**: holds in every route changed in this window.
- **Earlier fixes that hold**: A-1, A-2, A-4, A-5, A-6, A-9, A-11, A-12.
- **Architecture**: advisory lock IDs are unique; the bare `read_session` is called only in `deps.py`; core imports of `app.platform` are the known existing ones.

## Not verified

- F-BE-004, 005, 006, 007, 009, 011 and 012 are from reading; none was run against the real app.
- F-BE-001/002 use a mock server. Worth one confirmation on the real order page.
- Live schema versus ORM (check 13): SSH was not allowed. No migrations in scope.
- iPhone HEIC photos: `image/heic` is refused. Whether iOS converts to JPEG for this file input was not tested; it matters because shop-floor photos are an advertised use.
