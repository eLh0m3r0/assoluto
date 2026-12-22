# Audit brief — run 2026-12-22-1701

**Request (operator):** detailed E2E security audit, including a functional
and business review of functionality added in the last 60 days.

**Tip:** `1b1db92` (`main` = `production`). **Previous runs:**
`2026-10-03-full` (last full security audit, at `015496f`) and
`2026-12-12-polish` (reviews done while building the December release).

## Scope

| Perspective | Scope |
|---|---|
| Security | **Whole application.** Weight on code no independent security audit has seen: everything after `015496f` (2026-10-04 → 2026-12-13) |
| Backend, functional, business | **Changes since 2026-10-23** (60 days): `git diff bef382f3..main` — one release, 52 commits, 2026-12-12/13 |

What the 60-day window contains (summary: `docs/audit-runs/2026-12-12-polish/CHANGES.md`):

1. Uploads: new allow/block lists, ZIP / STEP / STL / IGES / XLSX / DOCX, staff
   uploads past draft, size hint, thumbnails with ETag
2. Item autosave: visible failures, out-of-band refresh of the total card,
   `page_expected_total` (protects quote confirmation, "LOGIC-2")
3. Friendly HTML errors for 400/409/413/422; expired-session POST → login with `next`
4. Exports (CSV / POHODA / Money) honour the work queue
5. Archived customer: order edit, reorder, names in lists
6. Bulk status change: failed order numbers in an error flash
7. Price note next to the amount; PDF subtotal "—"; last price with its source order
8. Requested date shown and used for sorting when nothing is promised
9. Responsive redesign: navigation, card lists, filters, print, dark mode
10. Marketing copy: pricing banner, plans, features, security, hero mock

October work (public demo, POHODA/Money export, early access, DPA, time zones,
outbox, retention, GDPR export/erase, Stripe state machine) is **outside** the
60 days. Security covers it; others mention it only where the December change
touches it.

## Rules

- The local Postgres database `portal` belongs to the orchestrator's live
  tests. Do **not** run pytest against it, seed it or wipe it. Reading code and
  running DB-free snippets (`uv run python -c …`) is fine.
- Production: single read-only GET/HEAD requests only. No form submits, no
  logins, no load, no SSH.
- Do not create or drop databases. Do not commit, push, or edit anything outside
  `docs/audit-runs/2026-12-22-1701/`.
- The repository is **public**: write no secrets or personal data into reports.
- Read the previous findings first; mark a repeat as `persisted`, a returned bug
  as `regressed`. Do not re-file items already decided as won't-fix or listed
  under "Známé meze" / "Zbývá" in CHANGES.md unless the impact is worse than
  stated there.
- Every finding needs `file:line`, a concrete failure scenario, and how it was
  checked. Label anything not proven as `unverified`. Prefer ten solid findings
  to forty weak ones, and list what you checked and found clean.
