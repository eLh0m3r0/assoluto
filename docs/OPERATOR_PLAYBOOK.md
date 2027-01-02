# Operator playbook

Things you do **after the VPS is up** and the app is deployed — the
"day 2" ops work. Complements:

- [`LAUNCH_CHECKLIST.md`](LAUNCH_CHECKLIST.md) — pre-launch admin (domains, trademark, legal)
- [`ENV.md`](ENV.md) — full env var reference
- [`DEPLOY_HETZNER.md`](DEPLOY_HETZNER.md) — VPS provisioning + CI setup

If you're wiring up a fresh production instance, work through
sections 1 → 4 in order. Once live, sections 5+ are per-need.

---

## 1. Enable real billing (Stripe)

Without this, the billing UI runs in **demo mode**: subscriptions are
flipped locally to `trialing` but no money moves, no invoices are
issued, upgrade clicks silently no-op because `stripe_price_id` is
NULL on every plan row.

### 1.1 Stripe account

1. Create Stripe account at [stripe.com](https://stripe.com) under your
   legal entity (not a personal account). Identity verification takes
   ~1 business day.
2. Complete **Activate payments** (Dashboard → Home → Activate your
   account). Until this is done, you only have **test mode keys** —
   fine for staging, not OK for production.
3. If you're a CZ VAT payer, enable **Stripe Tax** (Dashboard → Tax).
   Set your home jurisdiction to Czech Republic, VAT rate 21 %, price
   behavior **Exclusive** ("list prices shown bez DPH"). Czech B2B
   with a valid VAT ID triggers reverse-charge automatically.

### 1.2 Create products + prices

In Dashboard → Products → **+ Add product**, create one product per
plan tier. Each needs a *recurring monthly* price, currency CZK, tax
behavior **Exclusive**.

| Product | Monthly price | Notes |
|---|---|---|
| Starter | 490 CZK | `code = starter` in our DB |
| Pro | 1 490 CZK | `code = pro` |

After saving, click the product → **Pricing** tab → copy the Price
ID (`price_...`) for each.

> **Yearly pricing**: the marketing page mentions "2 months free"
> annual rates (4 900 / 14 900 CZK), but the schema + code don't
> support yearly prices yet. If you want them now, create an
> `app/platform/billing/models.py` `yearly_price_cents` column via
> migration + a `stripe_price_*_yearly` env var + checkout flow
> picks based on a query param. Out of scope for the first launch.

### 1.3 Webhook endpoint

Dashboard → Developers → Webhooks → **+ Add endpoint**:

- URL: `https://assoluto.eu/platform/webhooks/stripe`
- Events to send (minimum):
  - `checkout.session.completed`
  - `invoice.paid`
  - `invoice.payment_failed`
  - `customer.subscription.updated`
  - `customer.subscription.deleted`

Click **Add endpoint** → scroll to **Signing secret** → **Reveal** →
copy (`whsec_...`). Each webhook has its own secret; staging and
production should have separate endpoints + separate secrets.

### 1.4 Wire keys into production

Five env vars go into `/etc/assoluto/env` on the VPS:

```bash
ssh -i ~/.ssh/hetzner_assoluto deploy@<VPS_IP>

# Edit (or use sed, see "Atomic edit pattern" at the bottom of this
# file for a safe template).
nano /etc/assoluto/env
```

Fill:

```ini
STRIPE_SECRET_KEY=sk_live_...
STRIPE_PUBLISHABLE_KEY=pk_live_...
STRIPE_WEBHOOK_SECRET=whsec_...
STRIPE_PRICE_STARTER=price_...
STRIPE_PRICE_PRO=price_...
```

Then roll the web container so the lifespan hook can pick them up:

```bash
cd /opt/assoluto
docker compose --env-file /etc/assoluto/env \
  -f docker-compose.yml -f docker-compose.prod.yml \
  up -d --force-recreate --no-deps web
```

On boot the app logs `stripe_price.sync.updated code=starter
price_id=price_...` — that's `_sync_stripe_prices_from_env` UPSERTing
the env value into `platform_plans.stripe_price_id`. Empty env values
are skipped; existing DB rows are left alone.

### 1.5 Verify

- Navigate `https://assoluto.eu/platform/billing` as a verified
  platform admin.
- Click **Upgrade to Starter** → you should be redirected to Stripe
  Checkout (not a silent 404). Use a
  [test card number](https://docs.stripe.com/testing#cards).
- After successful payment, the webhook fires `invoice.paid` → we
  record the invoice in `platform_invoices` → the dashboard shows the
  row with two download links: **Doklad** (our CZ-compliant PDF) +
  **Stripe PDF** (Stripe-hosted receipt).

---

## 2. Email deliverability (Brevo DKIM)

Without DKIM, Gmail + Microsoft 365 route every outbound mail to
spam. This is the #1 cause of "my users never got the invite" reports.

1. **Brevo dashboard** → Senders & IP → Senders → **Authenticate
   domain** → pick `assoluto.eu`.
2. Brevo generates TXT records for you:
   - `brevo._domainkey.assoluto.eu` (DKIM)
   - `mail._domainkey.assoluto.eu` (secondary — only some sends)
3. **Porkbun DNS** → domain `assoluto.eu` → DNS Records → **+ Add**:
   - Type `TXT`, host `brevo._domainkey`, value from Brevo
   - Save. Repeat for `mail._domainkey` if provided.
4. Wait 15 min for DNS propagation. In Brevo click **Verify**.
5. Upgrade DMARC from monitoring to enforcement after ~2 weeks of
   clean `rua@dmarc.brevo.com` reports:
   ```
   _dmarc.assoluto.eu  TXT  "v=DMARC1; p=quarantine; rua=mailto:rua@dmarc.brevo.com"
   ```
   `p=quarantine` puts failing mail into spam; `p=reject` is the
   final step once you're confident.

Verify end-to-end:

```bash
# Current DNS state
host -t TXT assoluto.eu
host -t TXT brevo._domainkey.assoluto.eu
host -t TXT _dmarc.assoluto.eu

# Send a test through our SMTP path directly
ssh -i ~/.ssh/hetzner_assoluto deploy@<VPS_IP> \
  'cd /opt/assoluto && docker compose --env-file /etc/assoluto/env \
    -f docker-compose.yml -f docker-compose.prod.yml exec -T web python -c "
from app.config import get_settings
from app.email.sender import SmtpSender
s = get_settings()
SmtpSender(s).send(to=\"you@gmail.com\", subject=\"[assoluto] deliverability check\",
                   html=\"<p>If you see this in inbox (not spam), DKIM is live.</p>\",
                   text=\"OK\")
"'
```

Check the Gmail raw header (⋮ → Show original). Look for:

- `dkim=pass header.i=@assoluto.eu` ✅
- `spf=pass` ✅
- `dmarc=pass` ✅

---

## 3. Off-site backup (rclone)

Daily Postgres dumps run at 03:00 via cron
(`/home/deploy/backups/portal-YYYYMMDD-HHMMSS.sql.gz`, 14-day
rotation). **These live on the same VPS.** One hardware failure = all
customer data gone. Off-site mirror is non-negotiable.

### 3.1 Pick a destination

| Provider | Monthly cost at 10 GB | EU region |
|---|---|---|
| **Backblaze B2** | ~€0.05 | Yes (EU Central) |
| **Hetzner Storage Box** | €3.50 flat (1 TB) | Yes |
| **Wasabi** | ~€0.07 | Yes (Amsterdam) |

B2 is cheapest for small volumes; Hetzner Storage Box is already
inside your provider so no egress fees.

### 3.2 Install rclone on the VPS

```bash
ssh -i ~/.ssh/hetzner_assoluto deploy@<VPS_IP>

# rclone needs sudo for /usr/local/bin install; if you don't have
# sudo, drop the binary in /home/deploy/bin/ instead.
curl https://rclone.org/install.sh | sudo bash

rclone version
```

### 3.3 Configure the remote

```bash
rclone config
# n) New remote
# name: b2   (or hetzner, wasabi — match scripts/backup.sh env var)
# Storage type: backblaze-b2 (or s3 for Wasabi, sftp for Hetzner)
# Account ID + Application Key: from your provider dashboard
# Accept defaults
# q) Quit
```

Test the remote:

```bash
rclone lsd b2:
# Should list your buckets (may be empty)

rclone mkdir b2:assoluto-backups
```

### 3.4 Wire into the backup script

Add to `/etc/assoluto/env`:

```ini
RCLONE_REMOTE=b2:assoluto-backups
```

The cron runs `scripts/backup.sh` which already picks `RCLONE_REMOTE`
up — after the pg_dump completes locally it `rclone copy`-ies to the
remote.

### 3.5 Verify

```bash
# Force a manual run
bash /opt/assoluto/scripts/backup.sh
tail -20 /home/deploy/assoluto-backup.log

# Should see lines like:
# [backup] Syncing to b2:assoluto-backups
# [backup] Transferred: portal-20260423-215142.sql.gz

# And on the remote:
rclone ls b2:assoluto-backups
```

Run a **restore drill** every 3 months — `rclone copy` a dump back,
`gunzip`, `psql -d portal_test < dump.sql` into a throw-away DB.
Dumps you can't restore aren't backups.

---

## 4. VAT / invoice identity

CZ tax-compliant invoice PDFs (`/platform/billing/invoices/{id}.pdf`)
are generated from operator identity in env + per-tenant fields.

### Operator side (env on VPS)

| Var | Required | Notes |
|---|---|---|
| `PLATFORM_OPERATOR_NAME` | yes | Legal entity name |
| `PLATFORM_OPERATOR_ICO` | yes | IČO, 8 digits |
| `PLATFORM_OPERATOR_DIC` | if VAT-registered | Format `CZxxxxxxxx`. Empty = non-payer, simpler "Faktura" header |
| `PLATFORM_OPERATOR_ADDRESS` | yes | Free text, used on `/imprint` and invoice |
| `PLATFORM_OPERATOR_EMAIL` | yes | Contact for legal pages |

After editing, roll the web container (see §1.4). Invoice templates
re-read each request.

### Tenant side (per paying customer)

When the customer's VAT ID changes, update `tenants.settings` JSONB:

```sql
UPDATE tenants
  SET settings = jsonb_set(
      COALESCE(settings, '{}'::jsonb),
      '{billing_dic}', to_jsonb('CZ12345678'::text))
  WHERE slug = 'acmeco';
```

Fields consumed by the invoice PDF under `tenants.settings`:

- `billing_name` (optional, falls back to `tenants.name`)
- `billing_address`
- `billing_ico`
- `billing_dic`

No schema change needed — `settings` is free-form JSONB already used
by `default_locale`.

### Price note on the tenant's own order PDFs

The order PDFs a tenant hands to *its* clients
(`/app/orders/{id}.pdf`) say nothing about VAT by default: the portal
cannot know whether the supplier is a VAT payer or whether its prices
are net or gross, and a guess would be a false statement on a commercial
document. The tenant admin writes the sentence that is true for them in
**Administration → Portal settings → "Price note on order PDFs"** (e.g.
"Ceny jsou uvedeny bez DPH." or "Nejsme plátci DPH."). It is printed
under the totals of every order PDF; empty = nothing printed (the
default). Stored as `tenants.settings.price_note` (max 500 characters,
up to 4 lines); changes are audited as `tenant.settings_updated`.
Nothing for the operator to configure.

---

## 5. Managing plans after launch

Use this decision matrix before changing anything plan-related:

| What you're changing | Where to change it |
|---|---|
| Stripe price ID (Stripe rotated it) | ENV → `STRIPE_PRICE_*` → roll web container |
| Plan limit (e.g. Starter 3→5 users) | DB → `UPDATE platform_plans` |
| Plan price in CZK (e.g. 490→590) | ALL of: Stripe (new Price), ENV (new ID), DB (cents), template |
| Feature list on pricing page | `app/templates/www/pricing.html` (commit + deploy) |
| New tier added (Pro+ between Pro and Enterprise) | Migration (new row) + ENV (new price ID) + template |
| Plan removed from signup | DB → `UPDATE platform_plans SET is_active = false` |

### 5.1 Raise a limit

Starter should get 50 contacts instead of 20:

```bash
ssh -i ~/.ssh/hetzner_assoluto deploy@<VPS_IP>
cd /opt/assoluto
docker compose --env-file /etc/assoluto/env \
  -f docker-compose.yml -f docker-compose.prod.yml \
  exec -T postgres psql -U portal -d portal \
  -c "UPDATE platform_plans SET max_contacts = 50 WHERE code = 'starter';"
```

No deploy needed — `ensure_within_limit` reads the current DB row on
every creation request. Update `app/templates/www/pricing.html` in
the same pass to keep the marketing page honest.

### 5.2 Change a monthly price

Existing subscribers **stay on the old price** because Stripe holds the
Price ID on their subscription object. Only new checkouts pick the
new price.

```
1. Stripe: Products → Starter → + Add another price → 590 CZK/month
   → copy new price_id

2. VPS /etc/assoluto/env:
   STRIPE_PRICE_STARTER=price_NEW_ID   # replace the old value

3. psql on prod (via docker exec):
   UPDATE platform_plans
     SET monthly_price_cents = 59000, currency = 'CZK'
     WHERE code = 'starter';

4. Repo: app/templates/www/pricing.html: "490 CZK" → "590 CZK".
   Commit + push → deploy workflow picks it up.

5. Roll the web container so the boot-time sync picks up the new
   env value:
   docker compose ... up -d --force-recreate --no-deps web
```

Boot log should show `stripe_price.sync.updated code=starter
price_id=price_NEW_ID`. Verify from the pricing page.

### 5.3 Add a new tier

```
1. Stripe: new Product + Price. Copy price_id.

2. Repo:
   - alembic revision --autogenerate -m "add pro_plus plan"
     (or handwrite an op.execute INSERT into platform_plans)
   - app/config.py: add `stripe_price_pro_plus` Field
   - app/main.py::_sync_stripe_prices_from_env: add
     "pro_plus": settings.stripe_price_pro_plus
   - app/templates/www/pricing.html: new card
   - .env.example: document STRIPE_PRICE_PRO_PLUS

3. Deploy (migration runs automatically via docker entrypoint).

4. VPS /etc/assoluto/env:
   STRIPE_PRICE_PRO_PLUS=price_...
   → roll web container.
```

### 5.4 Discontinue a tier

Existing subscribers keep their plan (Stripe drives billing); only
signup/upgrade UI stops offering it.

```sql
UPDATE platform_plans SET is_active = false WHERE code = 'starter';
```

Remove the card from `pricing.html` + commit. No Stripe action
required — Stripe Prices don't get "discontinued", just not-offered.

---

## 6. Per-environment notes

The DB column `platform_plans.stripe_price_id` is **environment-
local**: staging and production have different Stripe accounts, so the
same plan row shouldn't share a price ID. The app enforces this
implicitly — the boot-time sync reads env and writes what's there.
Just make sure you use **live mode** price IDs on production and
**test mode** price IDs on staging.

Webhook secrets are per-endpoint: staging and production have
separate Stripe endpoints and separate secrets. Don't share.

---

## 7. Atomic edit pattern for `/etc/assoluto/env`

Always back up before editing:

```bash
ssh -i ~/.ssh/hetzner_assoluto deploy@<VPS_IP>

cp /etc/assoluto/env /etc/assoluto/env.bak-$(date +%Y%m%d-%H%M%S)

# Single-key update without re-typing the whole file:
sed -i 's|^STRIPE_SECRET_KEY=.*|STRIPE_SECRET_KEY=sk_live_new|' \
    /etc/assoluto/env

# Verify the diff
diff /etc/assoluto/env.bak-<timestamp> /etc/assoluto/env
```

Never commit `/etc/assoluto/env` to git. It's deploy-owned mode 600;
only the `deploy` user reads it.

---

## 8. What's intentionally NOT managed by ops

These are engineering tasks, not operator config:

- **Plan `max_users` enforcement** — coded in `app/platform/usage.py::ensure_within_limit`.
- **Stripe webhook event handling** — coded in `app/platform/billing/webhooks.py`. New event types require a code change.
- **Tax calculation** — delegated to Stripe Tax. We just pass the VAT ID; Stripe computes.
- **Invoice PDF layout** — `app/services/invoice_pdf_service.py`. Compliance tweaks = code change.

If you find yourself wanting to edit these via SQL or env, stop and
file a ticket instead.

---

## 9. Demo tenant and the public demo (`app/demo/`)

A ready-to-show portal for a Czech sheet-metal / CNC job shop — for
trade fairs (MSV Brno), sales calls and, since E3, a **public demo
anyone can enter from the website without signing up**. The seed creates
**"CNC Dílna Vzorová s.r.o."** with 3 staff users, 6 fictional clients
(Strojírna Ukázková, Kovovýroba Vzorová, …) and 11 contacts (some only
invited, so the "last sign-in" column and the activation nudges have
something to show), a priced catalogue in CZK, 29 orders covering
every status (line items, comments incl. internal notes, requested +
promised dates, one order in production past its promised date, three
quotes waiting for the customer persona), client-owned material with
receive / consume / return movements, and fictional drawings (PDF
rendered at seed time with a large "UKÁZKA / SAMPLE" watermark,
thumbnails included) attached to most orders. The order PDFs carry the
price note "Ceny jsou uvedeny bez DPH." (`tenants.settings.price_note`).

The public demo is shared, so its customer persona must always have a
quote to confirm: when a visitor enters as the customer and every one of
the persona's quotes has been confirmed, `POST /demo/enter` re-creates
one from the seed's templates (flagship first) with a fresh order number
and the already stored drawings, then lands on it. Only the public demo
tenant does this; the nightly reset removes the extra orders.

All names are fictional, every email ends in `.example.com`, no IČO/DIČ
is set. Prices are illustrative.

### Seeding by hand

The seed lives in the app package, so it runs inside the container:

```bash
ssh deploy@<VPS_IP> \
  "docker exec -i assoluto-web-1 python -m app.demo.seed --slug ukazka --password '<pick-one>'"
```

(`python -m scripts.seed_demo …` is a thin wrapper and still works.)
Production uses the slug **`ukazka`** (`https://ukazka.assoluto.eu`,
seeded 2026-10-04): `demo` was already taken by an older tenant there.

- Omit `--password` and a random one is generated and printed. With a
  password you can still sign in at `/auth/login`… on any tenant *except*
  the public demo, where `/auth/login` leads to the `/demo` chooser.
- **Re-run any time**: it wipes and recreates only that tenant's data —
  DB rows **and every S3 object under `tenants/<slug>/`** — so dates stay
  relative to today and whatever a prospect clicked is gone.
- `--no-files` skips S3 entirely (no drawings, no clean-up) — for a box
  without object storage.
- It refuses to touch a tenant it did not create (marker
  `tenants.settings.demo_seed`); `--force` overrides — never point it at
  a real customer's slug.
- `demo` is on the signup reserved-slug list, so nobody can register it.
- The demo tenant has no subscription row, so plan limits don't apply.

### The public demo (`PUBLIC_DEMO_TENANT`)

Turn it on with one line in `/etc/assoluto/env` and a redeploy/restart:

```
PUBLIC_DEMO_TENANT=ukazka
```

- **Entry:** `https://ukazka.<apex>/demo` → "See it as the supplier"
  (signs in as `vedouci@dilna-vzorova.example.com`, the shop's admin) or
  "See it as the customer" (`nakup@ukazkova.example.com`, the client's
  admin). No password; 20 entries / 15 min per IP. The marketing homepage
  hero and `/pricing` show **"Try the live demo — no sign-up"** linking
  there (hidden while the setting is empty).
- **Only a seeded tenant can be public.** If the slug belongs to a tenant
  without the `demo_seed` marker the demo stays off (`/demo` is 404, log
  `public_demo.refused`) and the nightly reset refuses it.
- **No e-mail of any kind** leaves that tenant — notifications, invites,
  resets, weekly summaries, quote reminders, the outbox retry job. Logged
  at info as `email.suppressed_public_demo`.
- **Blocked** (friendly banner message, nothing changes): password change
  and reset, profile name/e-mail change, staff and contact invitations and
  re-sends, enabling / disabling / role changes of users and contacts,
  tenant settings, GDPR self-erase and self-export, customer archive, the
  whole-portal ZIP export, anything under `/platform/`. Logout only clears
  the visitor's own cookie (a normal logout would sign out every visitor
  sharing the persona).
- **Allowed** — the point of the demo: browsing everything, orders and
  items, comments, status changes, quotes and confirmations, catalogue and
  material, POHODA / Money S3 / CSV / PDF downloads, notification
  preferences (harmless — no mail goes out).
- **Uploads:** images (PNG/JPEG/WebP) and PDF only, checked by content,
  up to 2 MB, at most 20 new files per rolling 24 h for the whole tenant.
- A yellow banner on every page ("This is a public demo with fictional
  data. Anything you change is reset every night." + "Create your own
  portal" → apex signup) and `X-Robots-Tag: noindex, nofollow` on the
  whole demo host.
- **Nightly reset** at **02:30 Europe/Prague** (scheduler job
  `reset_public_demo`, advisory lock 42 201) re-runs the seed with a random
  password and deletes visitors' files from S3. Visitors' sessions end
  with it and land back on `/demo`. Log line: `periodic.demo_reset.done`.
  To reset immediately, run the seed by hand (above).
- Visitors share the two personas, so they can see each other's changes
  (comments, orders) until the next reset. If someone posts something
  offensive, re-seed by hand.

## 10. Growth switches (activation, nurture, viral footer)

| Setting | Default | What it does |
|---|---|---|
| `TRIAL_NURTURE_ENABLED` | `false` | day-1 / day-7 / trial-ending mails to trial admins |
| `ACTIVATION_NUDGES_ENABLED` | `false` | day 2 "invite your first client" (only if nobody invited), day 5 "your client hasn't signed in — resend the invite" (only if invited contacts never signed in) |
| `POWERED_BY_URL` | empty | footer "Powered by Assoluto — a customer portal for manufacturers" shown to client contacts (portal + emails); empty = `https://<apex>` from `PLATFORM_COOKIE_DOMAIN`, `off` = disabled |

Both mail switches need `FEATURE_PLATFORM=true`; flip them only after
reading the copy (`app/email/templates/trial_*` and `activation_*`) in
Czech **and** English. Nurture and activation mails go **only to
verified signups** — an identity that never clicked the verification
link receives nothing beyond that one mail.

- **Funnel:** `/platform/admin/funnel` — per signup week: verified
  signups → portal created → first client invited → first client
  sign-in → first order by a client, with unverified signups shown as an
  excluded count, plus per-tenant activation columns and the number of
  signups that came through the footer link.
- **MRR** on the dashboard counts only `status = 'active'`
  subscriptions. When you invoice a client by bank transfer, set their
  subscription to `active` in the subscription editor so it counts.
- **White-label one tenant** (hide the footer):

  ```sql
  UPDATE tenants SET settings = settings || '{"hide_powered_by": true}'
  WHERE slug = '<slug>';
  ```
- **Footer attribution:** the link carries `?ref=portal&t=<tenant slug>`.
  A signup that arrives from it (directly, or from the homepage with that
  query string one click earlier) stores
  `tenants.settings.signup_ref = {"ref": "portal", "t": "<slug>"}` — no
  cookie involved.

## 11. End of early access: runbook for 1 July 2027

Early access ends on 30 June 2027 at midnight Prague time
(`EARLY_ACCESS_UNTIL`). Every trial that nobody converted ends at the same
moment, so do the work in June, not on the day.

**What happens on its own** (no Stripe, times in UTC):

| When | What |
|---|---|
| 14 and 3 days before | Reminder e-mail to the tenant's admins |
| Any time before | The billing page has "Ask for an invoice". A click e-mails you (`PLATFORM_OPERATOR_EMAIL`) and is shown in the tenant's subscription editor |
| 1 Jul 03:45 | Trials without "Paid until" expire. Access continues for 3 days |
| 1 Jul 07:00 | Tenant e-mail: the free period has ended, access until 3 July |
| 2 Jul 07:00 | Tenant e-mail: last warning with the date |
| 4 Jul 04:00 | Portals nobody asked to keep are switched off |
| 18 Jul 04:00 | Portals with an open request are switched off (14 days later than the others), last warning on 10 July |

A request extends access once. Asking again does not add days.

**Early June**

1. `/platform/admin/dashboard`: list tenants on a trial. Call the ones that
   really use the portal, do not rely on the e-mails.
2. Agree the price. In the subscription editor fill in "Agreed price per
   month" (empty = list price). The customer sees it on the billing page
   and it counts towards MRR.
3. Check that the billing details (company, IČO, address) are filled in.

**For every tenant that wants to continue**

1. Issue the invoice outside the app and send it.
2. Subscription editor: choose the plan, set the agreed price, save.
3. In the same visit use "Mark as active (manual billing)" with "Paid until".
   Any save closes the open request together with its 14 extra days, so do
   not save the price today and the date next week.

**1 to 4 July**

1. In the morning check that the e-mails left: log lines
   `periodic.expire_trials.done` and `periodic.billing_notices.done`.
   `periodic.billing_notices.no_recipient` means a tenant without a verified
   admin. Call them.
2. Go through the open requests before 4 July.
3. Switched off by mistake? Set "Paid until" in the editor, that turns the
   portal on again. Data stays for at least 30 days.

**After that, every invoiced customer**

- You get an e-mail 10 and 3 days before "Paid until". Send the next
  invoice and move the date once it is paid.
- If the date passes, the subscription becomes `past_due`. The tenant gets
  an e-mail at once and a last warning at least 7 days before the cut.
  Access ends 21 days after the subscription became overdue (Terms: more
  than 14 days overdue plus 7 days' notice).

## 12. Delete one tenant's data on request

The retention job purges a tenant 30 days after deactivation, if
`RETENTION_ENFORCE=true`. When a customer asks for deletion sooner:

1. Verify that the request comes from the customer's administrator and that
   they have exported what they need. **This cannot be undone.**
2. Deactivate the tenant in `/platform/admin/tenants`. The command refuses an
   active tenant and the public demo.
3. Dry run, then the real one:

   ```bash
   docker exec assoluto-web-1 python -m scripts.purge_tenant <slug>
   docker exec assoluto-web-1 python -m scripts.purge_tenant <slug> --enforce --confirm <slug>
   ```

It deletes the same things as the retention job: orders, clients, users,
products, assets, audit log, files and their copies in the off-site backup
bucket. Exit code 1 means the file storage or the backup bucket failed; run
it again, it is safe to repeat.

What stays: the tenant row (name, billing details), subscription and
invoices, because of accounting; the people's platform accounts, which they
delete themselves in their profile; and database dumps, which expire on
their own (14 days on the server, 180 days off-site). Tell the customer
about the dumps.

## 13. Bots on the signup form

Since August 2026 bots have sent the signup form every few days, each time
from another IP address and with somebody else's e-mail.

**What keeps fake portals out:** the form only mails a link. The portal and
the account are created after the link is opened and a password chosen, so it
takes access to the mailbox. Until then there is one row in
`platform_pending_signups`; the link works for 24 hours and the row is
deleted after 7 days (daily job `cleanup_abandoned_signups`).

**What keeps our mail away from strangers**, in this order: a hidden field
only bots fill in, a minimum time between opening and sending the form
(`SIGNUP_MIN_FILL_SECONDS`), the list of throwaway e-mail domains, Cloudflare
Turnstile, and five mails per mailbox and day (`jan+1@` counts as `jan@`;
a restart of the app resets the count).

**Turn Turnstile on** (free), not before **2 February 2027**: the privacy page
promises 30 days' notice of a new processor and announces that date. Write to
the admins of active portals too.

1. Cloudflare dashboard → Turnstile → Add widget. Hostname `assoluto.eu`,
   mode *Managed*. The domain does not have to use Cloudflare DNS.
2. Put both keys into `/etc/assoluto/env` (§7) and restart the app:
   `TURNSTILE_SITE_KEY=…`, `TURNSTILE_SECRET_KEY=…`. With only one of them it
   stays off.
3. Open `/platform/signup` and sign up once with your own address.

The privacy and cookies pages then describe Cloudflare by themselves. Check in
the browser's developer tools what the widget stores and correct /cookies §3 if
it says less. To
turn it off, empty both keys and restart.

| Log line | Meaning |
|---|---|
| `signup.honeypot_tripped` | the hidden field was filled in |
| `signup.bot_guard_refused` | `reason` is `too_fast`, `missing`, `expired`, `turnstile` or `turnstile_missing` (the widget was blocked in the browser) |
| `signup.requested` | the form passed and the link was mailed |
| `signup.completed` | the portal was created |
| `turnstile.unavailable` / `turnstile.misconfigured` | Cloudflare did not answer, or the secret key is wrong. Forms go through without the check; fix it |

Many `signup.requested` with no `signup.completed` means bots get as far as
the mail: turn Turnstile on, or switch the widget to a stricter mode.

### Fake accounts from before January 2027

The form used to create the portal at once. To delete those nobody confirmed (older than 14 days, never used).
This cannot be undone:

```bash
docker exec assoluto-web-1 python -m scripts.purge_unverified_signups --since 2026-08-23
docker exec assoluto-web-1 python -m scripts.purge_unverified_signups --since 2026-08-23 --confirm <count>
```

The first command only lists them. The second refuses if the count has
changed in the meantime. A signup with a confirmed e-mail, a sign-in, a
client, an order, a product, a second user or anything from billing is never
touched and is listed as left alone. Database dumps keep the rows until they
expire (14 days on the server, 180 days off-site).
