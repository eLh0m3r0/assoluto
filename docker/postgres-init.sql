-- Bootstrap SQL run once by the Postgres container on first start.
-- docker-entrypoint-initdb.d/ executes files here as the `postgres`
-- superuser, which is the only thing allowed to CREATE ROLE.

-- Application runtime role: non-owner, subject to RLS.
-- Only created if it doesn't already exist (idempotent across volume reuse).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'portal_app') THEN
        CREATE ROLE portal_app LOGIN PASSWORD 'portal_app';
    END IF;
END $$;

GRANT CONNECT ON DATABASE portal TO portal_app;

\connect portal

GRANT USAGE ON SCHEMA public TO portal_app;
-- Grant on existing tables (tenants may already exist from a previous run).
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO portal_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO portal_app;

-- Grant privileges on future tables/sequences created by the `portal` owner.
-- Every table a later migration creates is therefore open to portal_app
-- unless that migration takes the right away again. Two tables must not be:
--   email_outbox   owner only (addresses of all tenants, one-shot links);
--   audit_events   append-only (portal_app may SELECT and INSERT).
-- Migration 1015 revokes the rest; the block at the end repeats it, because
-- running this file again on an existing database would grant it back.
ALTER DEFAULT PRIVILEGES FOR ROLE portal IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO portal_app;
ALTER DEFAULT PRIVILEGES FOR ROLE portal IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO portal_app;

DO $$
BEGIN
    IF to_regclass('public.email_outbox') IS NOT NULL THEN
        REVOKE ALL ON email_outbox FROM portal_app;
    END IF;
    IF to_regclass('public.audit_events') IS NOT NULL THEN
        REVOKE UPDATE, DELETE ON audit_events FROM portal_app;
    END IF;
END $$;
