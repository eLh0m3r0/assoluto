# Environment variables reference

Complete reference of all settings read by `app/config.py`. Copy
`.env.example` to `.env` for local development; in production set
these on the container environment or in a secrets manager.

Variables marked **required in prod** must be explicitly set for a
production deployment — the defaults are insecure or point at
localhost services that won't exist.

## Application

| Variable | Type | Default | Prod required | Description |
|---|---|---|---|---|
| `APP_ENV` | `development` / `test` / `production` | `development` | yes | Controls scheduler start, error verbosity, CaptureSender vs SMTP |
| `APP_DEBUG` | bool | `true` | yes (set `false`) | FastAPI debug mode; exposes tracebacks |
| `APP_SECRET_KEY` | string | `dev-insecure-…` | **yes** | Signs session cookies, CSRF tokens, invite/reset tokens. Generate with `python -c "import secrets; print(secrets.token_urlsafe(64))"` |
| `APP_BASE_URL` | string | `http://localhost:8000` | yes | Used in email links (invite URLs, password reset) |

## Database

The portal uses **two Postgres roles** — see [ARCHITECTURE.md](ARCHITECTURE.md)
for the rationale.

| Variable | Type | Default | Prod required | Description |
|---|---|---|---|---|
| `DATABASE_URL` | DSN | `postgresql+asyncpg://portal_app:portal_app@localhost:5432/portal` | yes | Async DSN for the **runtime** app process (`portal_app` role, subject to RLS) |
| `DATABASE_SYNC_URL` | DSN | `postgresql+psycopg://portal:portal@localhost:5432/portal` | yes | Sync DSN for **Alembic migrations** and bootstrap scripts (`portal` owner role, bypasses RLS) |
| `DATABASE_OWNER_URL` | DSN | `postgresql+asyncpg://portal:portal@localhost:5432/portal` | yes | Async owner DSN for **background jobs and CLI scripts** that legitimately work across tenants |

## Tenancy

| Variable | Type | Default | Prod required | Description |
|---|---|---|---|---|
| `DEFAULT_TENANT_SLUG` | string | *(empty)* | no | Fallback tenant slug for single-tenant / self-host. When empty, tenant is resolved from subdomain or `X-Tenant-Slug` header |

## Localization (i18n)

| Variable | Type | Default | Prod required | Description |
|---|---|---|---|---|
| `DEFAULT_LOCALE` | string | `cs` | no | Default UI language when no cookie or `Accept-Language` header matches |
| `SUPPORTED_LOCALES` | comma list | `cs,en` | no | Which locale codes the server recognises (must have compiled `.mo` files in `app/locale/<code>/LC_MESSAGES/`) |

## Platform (hosted SaaS layer)

These only matter when `FEATURE_PLATFORM=true`. Self-hosted open-source
deployments can ignore them.

| Variable | Type | Default | Prod required | Description |
|---|---|---|---|---|
| `FEATURE_PLATFORM` | bool | `false` | no | Enable the `app/platform/` package: global Identity, tenant switcher, platform admin, self-signup, billing |
| `PLATFORM_COOKIE_DOMAIN` | string | *(empty)* | if platform on | Parent domain for the cross-subdomain platform session cookie, e.g. `.portal.example.com`. Leave empty for single-host dev |
| `SIGNUP_MIN_FILL_SECONDS` | int | `5` | no | Bot guard on `/platform/signup`: a form sent sooner than this after the page was rendered is refused and has to be sent again. `0` = off. |
| `TURNSTILE_SITE_KEY` | string | *(empty)* | no | Cloudflare Turnstile on `/platform/signup`, checked before any e-mail is sent. Active only together with the secret key; `/privacy` then lists Cloudflare. |
| `TURNSTILE_SECRET_KEY` | secret | *(empty)* | no | Secret key of the same Turnstile widget |
| `EARLY_ACCESS_UNTIL` | ISO date | `2027-06-30` | no | Early access (E1): hosted access is free until the **end of this day, Europe/Prague**. A trial's effective end is `max(trial_ends_at, this date)` (local trials only — not canceled, paid, Stripe-managed or operator-suspended); new signups store it as their trial end. Drives the expiry job, the 14/3-day "ending" reminders, the billing page, the in-app banner, the marketing banner / "Start free" CTAs and the Terms clause; everything flips back to the 30-day trial after the date. Empty = off |

## Billing (Stripe)

All Stripe variables are optional. Leaving `STRIPE_SECRET_KEY` empty
runs billing in **demo mode** — the UI works but no Stripe API calls
are made. Setting these switches to **live mode** automatically.

| Variable | Type | Default | Prod required | Description |
|---|---|---|---|---|
| `STRIPE_SECRET_KEY` | string | *(empty)* | no (demo) / yes (live) | Secret API key from Stripe dashboard. Starts with `sk_test_` / `sk_live_` |
| `STRIPE_PUBLISHABLE_KEY` | string | *(empty)* | optional | Publishable key for frontend integrations (not currently used by the server-rendered UI) |
| `STRIPE_WEBHOOK_SECRET` | string | *(empty)* | live | Signing secret from the Stripe webhook endpoint — used to verify `POST /platform/webhooks/stripe` payloads |
| `STRIPE_PRICE_STARTER` | string | *(empty)* | live | Stripe Price ID for the Starter plan (`price_xxx`) |
| `STRIPE_PRICE_PRO` | string | *(empty)* | live | Stripe Price ID for the Pro plan |

## S3 / Object storage

| Variable | Type | Default | Prod required | Description |
|---|---|---|---|---|
| `S3_ENDPOINT_URL` | URL | `http://localhost:9000` | yes | Internal endpoint the app uses for S3 API calls (MinIO in dev, managed S3 in prod) |
| `S3_PUBLIC_ENDPOINT_URL` | URL | *(empty)* | recommended | Browser-facing endpoint baked into presigned download URLs. Leave empty to reuse `S3_ENDPOINT_URL`. In docker-compose set to `http://localhost:9000` so the browser can reach MinIO |
| `S3_ACCESS_KEY` | string | `portal` | yes | S3 access key |
| `S3_SECRET_KEY` | string | `portalportal` | yes | S3 secret key |
| `S3_BUCKET` | string | `portal` | yes | Bucket name (auto-created at app startup) |
| `S3_REGION` | string | `eu-central-1` | yes | S3 region for signature |
| `S3_USE_SSL` | bool | `false` | yes (set `true`) | Use HTTPS for S3 connections |

## SMTP

| Variable | Type | Default | Prod required | Description |
|---|---|---|---|---|
| `SMTP_HOST` | string | `localhost` | yes | SMTP server hostname |
| `SMTP_PORT` | int | `1025` | yes | SMTP port (1025 = MailHog dev, 587 = STARTTLS prod) |
| `SMTP_USER` | string | *(empty)* | if SMTP requires auth | SMTP login username |
| `SMTP_PASSWORD` | string | *(empty)* | if SMTP requires auth | SMTP login password |
| `SMTP_FROM` | string | `Assoluto <noreply@localhost>` | yes | Sender address in outbound emails |
| `SMTP_STARTTLS` | bool | `false` | yes (set `true`) | Enable STARTTLS for SMTP connection |

## File uploads

| Variable | Type | Default | Prod required | Description |
|---|---|---|---|---|
| `MAX_UPLOAD_SIZE_MB` | int | `50` | no | Maximum file size per attachment in megabytes |

## Rate limiting / proxy

| Variable | Type | Default | Prod required | Description |
|---|---|---|---|---|
| `TRUSTED_PROXIES` | comma list | *(empty)* | if behind proxy | CIDR blocks / IPs of upstream proxies whose `X-Forwarded-For` we trust. Without this, rate-limit counters see only the proxy's IP → one global bucket. Set to Cloudflare's published ranges + your nginx egress in production. Leave empty for local dev (uses direct peer IP). |

## Logging

| Variable | Type | Default | Prod required | Description |
|---|---|---|---|---|
| `LOG_LEVEL` | `DEBUG` / `INFO` / `WARNING` / `ERROR` | `INFO` | no | structlog minimum level |
| `LOG_JSON` | bool | `false` | recommended (`true`) | `true` = JSON lines on stdout (for log aggregators); `false` = coloured dev console |

## Operations, e-mail reliability, retention

| Variable | Type | Default | Prod required | Description |
|---|---|---|---|---|
| `OPS_ALERT_EMAIL` | string | *(empty)* | recommended | Operator address mailed on every unhandled 500 and every crashed scheduler job (route, error type, request id, traceback frames; never bodies or cookies). Max one mail per error signature per 15 min. Empty = off |
| `READYZ_CHECK_S3` | bool | `true` | no | `/readyz` also probes the S3 bucket (2 s timeout, cached 30 s). `/healthz` stays static |
| `EMAIL_OUTBOX_ENABLED` | bool | `true` | no | Store every templated mail in `email_outbox` and retry failed sends with backoff (`deliver_email_outbox` job, every minute) |
| `APP_BUILD_ID` | string | *(empty)* | no | Static-asset cache-buster; empty = SHA-256 of the static directory computed at boot |
| `RETENTION_ENFORCE` | bool | `false` | decide | Retention job (04:30 UTC): purge tenants deactivated > 30 days (DB + S3), audit events > 3 years, orphaned attachment objects > 7 days. `false` = dry run, logs `retention.*.would_delete` only |
| `TRUST_TENANT_HEADER` | bool | `false` | no | Honour a client `X-Tenant-Slug` header in production. Off: the Host decides. Dev/test always honour it |
