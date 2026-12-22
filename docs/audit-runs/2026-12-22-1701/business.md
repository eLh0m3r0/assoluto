# Business / go-to-market audit — 2026-12-22-1701

Auditor: `business-auditor` · Tip: `1b1db92` (`main`) · Window: `bef382f3..main` (December release) plus
promise-vs-reality on the live site.

**Method.** Read the December diff (`app/main.py`, `app/routers`, `app/services`, templates), the previous
business / market / action-plan / roadmap documents and `docs/sales/`. Fetched 20 public pages of
`assoluto.eu` and `ukazka.assoluto.eu/demo` with single GETs on 2026-12-22. Rendered six marketing pages
locally with `EARLY_ACCESS_UNTIL` in the past and diffed them against today's text. Ran small DB-free
snippets for the upload allow-list, the export status sets and the access cut-off. No SSH, logins, form
submits or pytest.

**Severity** follows the auditor rubric: P0 = a promise the code breaks, or missing legal disclosure;
P1 = trust gap or pricing/terms drift with real cost; P2 = sales hygiene and smaller gaps. F-BIZ-002 and
F-BIZ-011 are broken written promises and would be P0 on the letter of the rubric. They are filed lower
because 002 is latent until somebody pays by invoice and 011 has little practical impact.

**Assumptions.** I have no usage data. Statements about what shops need or how many are VAT payers are
marked *(assumption)*.

## Summary

| Severity | Count | IDs |
|---|---|---|
| P0 | 0 | — |
| P1 | 5 | 001–005 |
| P2 | 11 | 006–016 |

**In one paragraph.** The December release is sound: nine of ten groups solve a real problem and none needs
to be taken back. The site is far more honest than in October, and its texts flip correctly on 1 February.
The risk is what happens to *accounts* on that date: every unpaid tenant expires in the same run, paying is
an e-mail plus a manual click, and the invoice path then cuts paying customers off faster than the Terms
allow. That needs attention before the first reminder goes out on 17 January.

---

## P1 findings

### F-BIZ-001 — 1 February: every unpaid tenant expires at once, and staying depends on an e-mail and a manual click
- **Where**: `app/tasks/periodic.py:285-375`, `app/templates/platform/billing/dashboard.html`, `app/email/templates/trial_ending.txt`, `docs/OPERATOR_PLAYBOOK.md`
- **Severity**: P1
- **Auto-fixable**: partly (e-mails and runbook yes; the offer is the operator's decision)
- **Description**: Early access ends Sunday 31 January 2027, 23:59:59 Prague time. The next expiry run sets every local trial it covers to `canceled`. Access then ends after 3 days, on Wednesday 3 February 23:59:59, and the following enforcement run deactivates the tenant. The tenant's own customers lose the portal at the same moment. The warnings are two e-mails (17 and 28 January), a calm banner in the last 14 days, and a "Subscription ended" banner after expiry. **No e-mail is sent on expiry or on deactivation.** During early access the billing page offers only a mailto link. After expiry it shows "Continue on Starter", but without Stripe that click only writes a log warning and shows a "we invoice by bank transfer" message: the operator is not alerted and the cut-off is not postponed. The operator has to invoice and then set "Paid until" by hand. A shop that writes on Tuesday evening and gets an answer within the promised 1 working day can already be cut off. No runbook covers the date.
- **Suggested fix**: (1) Decide by about **1 January** whether to keep the date, because Terms §4 and §12 require 30 days' notice for price or terms changes effective 1 February. (2) Make the "continue" click available before expiry too, and let it e-mail the operator and postpone the cut-off while the request is open. (3) Send an e-mail on expiry and one before deactivation. (4) Add a runbook: list of verified active trials, call each one in the week of 18 January, set "Paid until" before 31 January. (5) Have somebody at the inbox 31 January to 4 February.
- **Evidence**: `access_cutoff("canceled", current_period_end=<EA end>)` returns `2027-02-03 22:59:59 UTC`; `app/email/templates/` has `trial_ending14` and `trial_ending` but no expired or deactivated template; `app/platform/routers/billing.py:541-554` logs `billing.checkout_offline` and redirects, with the comment "The customer wants to pay — that is a lead"; searching the playbook for "early access" or "2027" returns nothing. How many tenants this affects is **unverified** (needs the production DB).

### F-BIZ-002 — A customer paying by invoice is cut off 3 days after "Paid until", without notice; the Terms promise more
- **Where**: `app/tasks/periodic.py:345-352` and `:415-440`, `app/templates/platform/admin/subscription_edit.html:76-95`, Terms §4 and §9
- **Severity**: P1 (P0 by rubric once the first invoiced customer exists)
- **Auto-fixable**: yes
- **Description**: Invoicing is the only way to pay today. The operator marks the tenant active with a "Paid until" date. On that date the job cancels the subscription, and 3 days later the tenant is deactivated. Terms §9(b) allow suspension for non-payment only **more than 14 days after the due date**, with prior notice and at least 7 days to remedy; annual invoices are due in 14 days. Nobody is warned beforehand: the reminder query selects only `trialing` and `demo`, the in-app banner has no branch for `active`, and the operator sees the date in the tenant list but gets no alert as it approaches. With monthly invoicing, one forgotten click a month takes down a customer who has paid, and that customer's clients with it.
- **Suggested fix**: For manually billed rows, use a grace period that matches the Terms (due date + 14 days + 7 days' notice) instead of `CANCEL_GRACE_DAYS`. Alert the operator 10 and 3 days before "Paid until", and e-mail the tenant before any cut. Until then, the operator should enter a date at least 5 weeks past the paid period.
- **Evidence**: SQL `OR (s.status = 'active' AND s.status_changed_at IS NOT NULL … AND s.current_period_end < :now)` sets `canceled`; `_NURTURE_TENANTS_SQL … WHERE s.status IN ('trialing', 'demo')`; Terms §9: "neuhrazení faktury více než 14 dní po splatnosti", "nápravnou lhůtou min. 7 dní".

### F-BIZ-003 — A shop-floor photo goes straight to the customer, and nothing on the form says so
- **Where**: `app/routers/orders.py:939-947`, `app/routers/attachments.py` (upload), `app/services/notification_service.py:707-750`, `app/templates/orders/detail.html` (attachments section)
- **Severity**: P1
- **Auto-fixable**: yes for the hint and the author/date; an internal flag needs a small migration
- **Description**: The release opened the upload form to staff in every state except Cancelled, for "a photo from the shop floor". Every attachment is visible to the customer and triggers an e-mail to them ("Karel uploaded zmetek.jpg"). Comments have an "Internal (staff only)" checkbox; attachments have no equivalent and no warning. The same release did add such a warning to the status note. A foreman documenting a defect, or a photo with another client's part in the background, reaches the customer immediately. Second gap: the attachment list shows type, size and item, but **not who added the file or when**. Files added during production now sit next to the agreed drawing with nothing to tell them apart, which is the "wrong revision" problem the homepage opens with.
- **Suggested fix**: Now: a line under the staff form, "Zákazník soubor uvidí a dostane e-mail", and author + date in the list, with a mark on files added after confirmation. Next: an `is_internal` flag on attachments, as comments have, defaulting to internal from "In production" on.
- **Evidence**: `build_order_attachment` sends staff uploads to `resolve_contact_audience`; the only help text on the form is "Up to {mb} MB · PDF, images, …"; `app/models/attachment.py` has no visibility column.

### F-BIZ-004 — The one-click POHODA export assumes the supplier is not a VAT payer, whatever the price note says
- **Where**: `app/templates/orders/list.html:21`, `app/services/accounting_export.py:113`, `app/routers/exports.py` (`vat_rate` default), `app/templates/admin/exports.html`
- **Severity**: P1
- **Auto-fixable**: yes
- **Description**: "Export to POHODA" on the order list downloads a file at once with `vat_rate=none`. The choice exists only on the Accounting export page and is not remembered. Shops with 5–50 employees are mostly VAT payers *(assumption)*, so the most visible button gives most of them orders without VAT, which the accountant has to correct one by one. The price note makes the gap wider. December put it next to the amount the customer confirms, and its help text suggests stating "whether prices include VAT". The export ignores it and always declares prices as net (`payVAT=false`). If a shop writes "ceny jsou včetně DPH" and exports at the standard rate, the accounting program adds VAT on top of a price that already contains it. The accountant is a co-decider on the purchase (market.md §2), so this is a poor first contact.
- **Suggested fix**: Add a tenant setting "VAT payer: no / standard / reduced" and "prices are net / gross". Use it as the default for both exports, and offer to generate the price note from it. Until then, link the list button to the export page instead of downloading.
- **Evidence**: `DEFAULT_VAT_RATE = "none"`; list link `/app/admin/exports/pohoda.xml{{ _csv_qs }}` carries no rate and its tooltip mentions only statuses; `docs/POHODA_EXPORT.md`: "`ord:payVAT` | always `false`". The effect inside a real POHODA is **unverified**.

### F-BIZ-005 — The site sells "who, when, why", but the order never shows who confirmed it
- **Where**: `app/templates/orders/_total_card.html`, `app/templates/orders/detail.html` (status history), `app/services/pdf_service.py:539-551`; claims on `/` and `/features`
- **Severity**: P1
- **Auto-fixable**: yes
- **Description**: The app stores who confirmed (`confirmed_by_user_id`, `confirmed_by_contact_id`), yet no screen or PDF displays it. The card and the PDF say "Confirmed total" and a date. The status history shows the change, the time and the note, not the person. Staff may legitimately confirm on the customer's behalf (CLAUDE.md §18), and then the customer sees "Potvrzeno dne …" for something they never clicked. In a price dispute neither side can settle it from the order. The name appears only in the dashboard activity feed (the 20 most recent events) and, for the supplier's admins, in the audit log. By the time a dispute starts, the customer's only trace is gone.
- **Suggested fix**: Show "Potvrdil(a) Jana Nováková (zákazník)" or "Potvrzeno dodavatelem — Karel Dvořák" on the card and in the PDF, and the actor on each history line.
- **Evidence**: Searching `app/` for `confirmed_by` finds only the model, the service that writes it and the demo seed. Features page: "Každý přechod je auditovaný — kdo, kdy, proč."; homepage: "kdo, kdy a s jakou poznámkou. Konec dohadování."

---

## P2 findings

### F-BIZ-006 — Editing the price note rewrites the terms shown on orders already confirmed
- **Where**: `app/routers/orders.py:912`, `:1474`; `app/services/pdf_service.py:568`
- **Severity**: P2
- **Auto-fixable**: yes (store the note with the confirmation)
- **Description**: The amount is frozen at confirmation, the note is read live from tenant settings. December placed it inside "You are confirming …", so it is now part of what the customer agrees to. If the supplier later changes "bez DPH" to "včetně DPH", every old order and PDF shows the new sentence next to the old confirmed amount.
- **Suggested fix**: Save the note with `confirmed_total` and show the saved text once an order is confirmed.
- **Evidence**: `"price_note": tenant_price_note(request.state.tenant)`; `_stamp_confirmation` stores total, time and actor only. The settings change is audited, so the supplier's admin can reconstruct it; the customer cannot.

### F-BIZ-007 — From two of the four work queues, the POHODA button always fails and leads to a dead end
- **Where**: `app/routers/exports.py:63-73`, `:147-150`; `app/templates/admin/exports.html`; `app/services/order_service.py:310-329`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: The queue filter is intersected with the default statuses (confirmed and later). "Awaiting quote" holds only Submitted orders and "Stale quotes" only Quoted ones, so the result is always empty. The admin is sent to the export page with "No orders match", where the queue stays as a **hidden field**. Changing dates or client does not help, and nothing on the page says a queue is active. More broadly, accountants export by period, not by "overdue" *(assumption)*. Overlapping files create duplicates in POHODA, which the documentation says and the UI does not.
- **Suggested fix**: Keep the queue filter for CSV. Hide the POHODA button in the two queues that cannot match, show the active queue on the export page with a "remove" link, and add one sentence about duplicates.
- **Evidence**: DB-free check of the status sets: `awaiting_quote EMPTY`, `stale_quotes EMPTY`, `no_promise` = confirmed, in_production, ready. `docs/POHODA_EXPORT.md`: "importing two overlapping files creates duplicate orders".

### F-BIZ-008 — "Founding price for good" is not backed by the Terms or by the app
- **Where**: `/` and `/pricing` (founding programme), Terms §4, billing dashboard, `docs/sales/pilot-agreement.md`
- **Severity**: P2
- **Auto-fixable**: copy yes; the wording is the operator's decision
- **Description**: The web promises the first 10 workshops 490 / 1 490 Kč "natrvalo". Terms §4 let the operator change prices unilaterally with 30 days' notice and contain no exception. The conditions differ by document: the web says "we will ask you" for a reference, the sales kit says "in exchange for", and only the pilot agreement says the price lapses on cancellation. In the app a founding customer sees "after early access 1 490 Kč / month", and the operator's MRR counts the list price. Nothing tracks how many of the 10 places are taken.
- **Suggested fix**: Add one sentence to Terms §4: founding price holds as long as the subscription runs without interruption and is exempt from the price-change clause. Use the same conditions everywhere, and store an agreed price per subscription.
- **Evidence**: Terms §4 "Provozovatel může jednostranně upravit ceny"; the dashboard prints `current_plan.monthly_price_cents`; searching Python code for "founding" returns nothing.

### F-BIZ-009 — Common workshop formats are refused, and the outcome can depend on the browser
- **Where**: `app/services/attachment_service.py:30-100`; `/`, `/features`, `/pricing`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: Refused by declared type: HEIC/HEIF (iPhone), TIFF (scanned drawings), CSV, TXT, old `.xls`, 7Z, RAR, video. The same RAR passes if the browser reports it as `octet-stream`, so two people get different answers. HEIC matters most now that staff are invited to upload photos; iPhones often convert to JPEG on upload, which I did not test. Conversely, the site undersells the change: it does not mention IGES, XLSX, DOCX or ZIP.
- **Suggested fix**: Allow HEIC, TIFF, CSV, TXT and XLS by extension, as CAD files are. Decide on RAR/7Z explicitly. Add "ZIP, XLSX, DOCX" to the pricing and features copy.
- **Evidence**: `is_allowed_upload("image/heic","IMG_1.heic")` → False; `("application/vnd.rar","v.rar")` → False; `("application/octet-stream","v.rar")` → True.

### F-BIZ-010 — Backup, DPA and deletion statements still disagree between pages
- **Where**: Terms §7 and §8, homepage FAQ, `/pricing`, `/privacy`, `/security`, `/dpa`
- **Severity**: P2 (remainder of ROADMAP N4)
- **Auto-fixable**: yes (copy)
- **Description**: Terms §8 and the homepage FAQ (twice) say backups are kept 14 days. Privacy, Security and the DPA say 14 days on the server **and 180 days off-site**. Pricing offers a "DPA na vyžádání" and Terms §7 invites customers to request one, although it is published at `/dpa`. The FAQ and pricing promise "okamžité smazání … do 48 hodin" without saying that copies stay in backups for up to 180 days. I found no tool for deleting one tenant immediately; the retention job acts only 30 days after deactivation.
- **Suggested fix**: Use the 14 + 180 wording everywhere and link `/dpa`. Change the deletion promise to "z provozních systémů do 48 hodin; ze záloh nejpozději do 180 dní", and add a per-tenant purge command.
- **Evidence**: Live text quoted above. The 180-day removal of single files is implemented (`app/ops/offsite_backup.py:174`); `docs/BACKUP_RESTORE.md:42` still says attachments never expire.

### F-BIZ-011 — Privacy promises log deletion after 90 and 14 days; the code deletes by size
- **Where**: `app/templates/www/privacy.html:90`, `:93`; `docker-compose.prod.yml:33-38`; `app/routers/public.py:253`
- **Severity**: P2 (P0 by rubric)
- **Auto-fixable**: yes (copy)
- **Description**: Failed logins (e-mail, IP) are written to the ordinary application log, so "90 days" and "14 days" apply to the same file. Its rotation is 3 × 20 MB with no time limit: a quiet server keeps logs for much longer, a busy one for less. The last-login time stays on the account for its whole life.
- **Suggested fix**: Say "rotated by size, typically within N weeks" after checking the server, or add time-based rotation. Describe last-login as account data.
- **Evidence**: `max-size: "20m"`, `max-file: "3"`; `_auth_logger.warning("auth.login.failed", email=…, ip=…)`. Any rotation configured outside the repository is **unverified**.

### F-BIZ-012 — Pricing sells the POHODA export; the homepage FAQ says CSV only; no real import has been tried
- **Where**: `/pricing` ("Export zakázek do Pohody (XML) — předejte hotové zakázky do účetnictví"), `app/templates/www/_home_faq.html`, ROADMAP N1
- **Severity**: P2
- **Auto-fixable**: yes (copy); the trial import needs a pilot
- **Description**: The FAQ answer to "Dá se to propojit s Pohodou nebo Money S3?" mentions only CSV and so hides the strongest argument for the accountant. Pricing mentions POHODA but not Money S3, and does not say the import is untested. The sales kit is the most honest of the three.
- **Suggested fix**: One wording everywhere: "Export přijatých objednávek do XML pro POHODA a Money S3; první import uděláme s vámi." Arrange the trial import before 1 February.
- **Evidence**: `docs/POHODA_EXPORT.md`: "No import into a real POHODA installation has been done yet"; `docs/sales/outreach.md` §1.

### F-BIZ-013 — Replies to order e-mails go to Assoluto, not to the supplier
- **Where**: `app/email/sender.py:145-150`, `app/routers/www.py:240-265`
- **Severity**: P2 (Reply-To part persisted from BIZ-11)
- **Auto-fixable**: yes
- **Description**: No e-mail sets `Reply-To`. A customer who answers "Nabídka čeká na potvrzení" with "can you do Friday?" writes to the platform's sender address. The operator gets other companies' business correspondence and has to forward it; the workshop thinks the client is silent. Contact-form leads have the same flaw: the visitor's address is only in the body. They also bypass the durable outbox, so after failed retries a lead survives only as a log line without its content.
- **Suggested fix**: Set `Reply-To` to the acting user or the tenant's contact on order mail, and to the visitor on contact mail. Route the contact form through the outbox.
- **Evidence**: `send()` sets Subject, From and To only; the `_safe_send` docstring names the contact form as the direct path. Deploy docs use `SMTP_FROM=team@assoluto.eu`; the production value is **unverified**.

### F-BIZ-014 — Homepage still carries invented-looking quotes and unmeasured numbers
- **Where**: `app/templates/www/index.html:85-125`, comparison section, `_home_faq.html`
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: The three problem cards are first-person sentences in quotation marks with no author. After the fake references were removed, they are the last text that reads like a testimonial. "Zadá první zakázku za 3 minuty bez školení", "30 minut, bez školení" and the ERP figures (200–800 tis. Kč, 5–25 tis. Kč / user) have no source. The sales kit forbids exactly this. I found no "best", "fastest" or "leading" claims.
- **Suggested fix**: Rewrite the cards in the second person without quotation marks. Time a real first order and use the result, or drop the number. Add a source and date to the ERP figures.
- **Evidence**: "„Každý den mi dvacet lidí volá, kde je jejich zakázka…“"; `docs/sales/outreach.md`: "Nic nevymýšlej".

### F-BIZ-015 — The Terms do not say Assoluto stands outside the contract between supplier and customer
- **Where**: Terms §2, §3, §10
- **Severity**: P2 (legal effect **unverified**; needs a lawyer)
- **Auto-fixable**: no
- **Description**: The portal now shows a binding-looking sentence ("Potvrzujete 18 600 Kč" plus the price basis). The Terms do not state that the resulting contract is solely between the supplier and its customer, or that the supplier is responsible for prices, VAT statements and drawings. §10 limits liability towards the supplier only; invited contacts accept no terms.
- **Suggested fix**: Add a short clause to §2, and a line near the confirm button naming the supplier as the contracting party.
- **Evidence**: Full text of Terms v1.2 read on 2026-12-22; no such clause.

### F-BIZ-016 — Small legal wording leftovers
- **Where**: Terms §5, Privacy §5
- **Severity**: P2
- **Auto-fixable**: yes
- **Description**: Terms call Assoluto an "ochranná známka", while `NOTICE.md` says the Czech filing is still in progress and the mark is unregistered. Privacy §5 still lists "daňové doklady", which a non-VAT payer does not issue (remainder of BIZ-15).
- **Suggested fix**: "označení Assoluto" until registration; "faktury a účetní záznamy".
- **Evidence**: `NOTICE.md:41-44`; live Privacy §5.

---

## Goal 1 — verdict per feature group

"Cost" is what it could cost the operator in support, disputes or liability.

| # | Group | Problem it solves | Is the rule right? | Missing / cost | Verdict |
|---|---|---|---|---|---|
| 1 | Uploads: types, ZIP, staff past draft | Drawing sets arrive as ZIP and STEP; the shop documents its work | ZIP and the CAD list: yes. Staff uploads: right idea, but visibility is undefined | 003, 009. ZIP contents are not checked, so the block list does not cover what is inside | **Adjust** |
| 2 | Item autosave, `page_expected_total` | Silent loss of a price while quoting | Yes. Your own edit refreshes the total, a colleague's does not slip into the confirmation | Nothing essential. Fewer "it didn't save" complaints | **Keep** |
| 3 | Friendly errors, expired session | Raw JSON and lost forms | Yes | After login the text must be entered again; the message says so | **Keep** |
| 4 | Exports honour the queue | List and file did not match | Right for CSV, weak for accounting | 004, 007. Risk of wrong VAT and duplicates | **Adjust** |
| 5 | Archived customer | An order could silently move to another firm | Yes, the most valuable fix in the release. Blocking reorder with a reason is right | The archive dialog does not warn about open orders, whose contacts then lose access and mail | **Keep** |
| 6 | Bulk status: failed order numbers | Nobody knew which orders did not move | Yes | The reason for each failure | **Keep** |
| 7 | Price note, PDF "—", last price with source | Net/gross disputes; a draft estimate mistaken for a quoted price | Yes, free text is safer than a guess by the portal | 004, 005, 006. Must be frozen at confirmation; still absent from the quote e-mail (known, deferred) | **Adjust** |
| 8 | Requested date shown and sorted | The planner could not see urgent enquiries | Yes, because it is muted and labelled "(požadováno)" and never counts as overdue | An enquiry whose requested date has passed is not highlighted | **Keep** |
| 9 | Responsive redesign | Foreman on a phone, office on a desktop | Yes, no workflow change | Real iPhone/iPad check still open (known) | **Keep** |
| 10 | Marketing copy | Which plan costs what; realistic mock | Yes | 008, 012, 014. The file-type change was not carried over to the site | **Keep**, finish the copy |

**Quote binding.** The core is right: a customer cannot confirm an amount other than the one on the page.
What is missing for it to settle a dispute is who confirmed (005) and on what price basis (006). Quote
validity is already on the roadmap as W3-3.

**Customer uploads after submitting** stay closed by the operator's decision of 12 December, so this is not
a finding. Two notes: a corrected drawing after submission has to travel by e-mail, which is the habit the
product wants to replace; consider opening uploads until confirmation. And the rule exists only in the UI:
the upload endpoint checks `can_upload_files`, not the order status (passed to the security and backend
auditors).

---

## Goal 2 — promise vs reality

| Topic | Result |
|---|---|
| Prices and limits | **OK.** Starter 1 490 Kč / 3 users / 10 GB, Pro 2 990 Kč / 10 users / 50 GB match migration `1011`. Production rows not checked |
| Trial length | **OK.** `TRIAL_DAYS = 30`; the longer of 30 days and early access applies |
| Page texts on 1 February | **OK, tested by rendering.** Homepage, pricing, features and signup switch to "30 dní zdarma" by themselves. The founding block stays. The Terms clause stays on purpose as a record |
| Accounts on 1 February | **Problem**: 001, 002 |
| Cancellation | **OK.** `CANCEL_GRACE_DAYS = 3`, self-service button exists |
| Refunds, annual payment | **OK.** Copy describes manual invoicing, which matches |
| Security claims | **OK** for Argon2id, RLS, single-use links, CSRF, HTTPS and support access, checked against project documentation only; the security auditor covers the code |
| Backups | **OK** in Privacy, Security and DPA; Terms and FAQ lag (010). `/healthz/backups` returned ok, which signals a recent off-site copy |
| File types | Everything listed on the site is accepted; the list is out of date (009) |
| ERP export | 004, 012 |
| Demo | **OK.** `https://ukazka.assoluto.eu/demo` returns 200, and every site link and sales template points there. `https://assoluto.eu/demo` returns a normal 404 page and **nothing points to it**. A redirect would help people who type it from memory |
| Support "1 working day" | Consistent everywhere. No tracker, autoresponder or stand-in; watch the holidays and 31 January – 4 February |
| Status page | `/status` is 404, no text promises one |
| Licence, self-hosting | **OK.** AGPL-3.0; platform is opt-in |
| Founder identity | **OK.** Name, IČO and address on homepage, security and imprint |
| Social proof | Honest: "Assoluto je nové…"; replace after the first agreed reference |

---

## Previous P0/P1 items

Production values marked "operator" could not be checked without SSH.

| Item | State |
|---|---|
| BIZ-01 (P0) free plans in demo billing | Resolved in code: production without Stripe leads to manual invoicing. Stripe keys: operator |
| BIZ-02 no way to pay for Starter | Resolved in code ("Continue on Starter"); with Stripe off it ends in an e-mail, see 001 |
| BIZ-03 plan change and proration | Resolved in code; the public text says "write to us". Stripe test-mode scenarios: operator |
| BIZ-04 / MKT-10 invented references | Resolved. Remainder in 014 |
| BIZ-05 encryption and off-site backups | Resolved in code and copy. Lifecycle rules, restore test: operator |
| BIZ-06 uptime and SLA claims | Claims resolved. External monitoring deliberately not done |
| BIZ-08 deletion after 30 days | Resolved in code. `RETENTION_ENFORCE=true` in production: operator |
| BIZ-09 bot funnel, MRR | Resolved in code (verified addresses only, paid subscriptions only). MRR ignores founding prices, see 008 |
| BIZ-10 deadlines and revisions | Resolved: promised date exists, revision claims removed. Revisions remain W3-2 |
| MKT-1, MKT-2 prices, contact limit | Resolved |
| MKT-3 accounting export | Built, **still open** as a sales argument until a real import (ROADMAP N1) |
| Plan: branch protection, GPG key in password manager, journald cap | Operator |
| Plan: 10 pilots, 3 references, 10 paying tenants by 31 December | Open; only the operator knows the numbers |

Smaller leftovers: BIZ-11 partly open (013), BIZ-15 (016), BIZ-16 partly open (no expiry e-mail, 001).

---

## Not verified

- Production database, environment and logs: number of active trials, plan rows, `EARLY_ACCESS_UNTIL`,
  `RETENTION_ENFORCE`, `SMTP_FROM`, Stripe state.
- Import into a real POHODA or Money S3.
- HEIC conversion on a real iPhone.
- The authenticated demo: I opened the chooser page but did not enter it.
- Legal conclusions (002, 008, 015) are a reading of the texts, not legal advice.

## Suggested order

1. By 1 January: decide on the date and the founding-price wording (001, 008).
2. Before 17 January, when the first reminder goes out: 002, then the "continue" request and expiry e-mail (001).
3. Small changes with a direct effect on disputes: 003 (hint, author and date), 005, 006, 013.
4. With the first pilot's accountant: 004, 007, 012.
5. One copy pass: 009–011, 014, 016. Lawyer: 015.
