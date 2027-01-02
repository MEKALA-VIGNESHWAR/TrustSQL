-- Create least-privilege read-only role for demo_shop target database.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'demo_ro') THEN
        CREATE ROLE demo_ro LOGIN PASSWORD 'demo_ro_dev';
    END IF;
END
$$;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
-- Server-side read-only default + no temp-table/schema creation for the RO role.
REVOKE CREATE, TEMPORARY ON DATABASE demo_shop FROM PUBLIC;
ALTER ROLE demo_ro SET default_transaction_read_only = 'on';
GRANT CONNECT ON DATABASE demo_shop TO demo_ro;
GRANT USAGE ON SCHEMA public TO demo_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO demo_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO demo_ro;
ALTER ROLE demo_ro SET statement_timeout = '10s';
