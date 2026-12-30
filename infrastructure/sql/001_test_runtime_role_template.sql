-- Makerspace V2 — Group E Least-Privilege Runtime Role Template (makerspace_v2_test)
-- NEVER commit real passwords. Replace <RUNTIME_PASSWORD> only via private execution.

CREATE ROLE makerspace_v2_test_runtime
    WITH LOGIN
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOREPLICATION
    NOBYPASSRLS
    PASSWORD '<RUNTIME_PASSWORD>';

-- Run connected to database: makerspace_v2_test
REVOKE ALL ON DATABASE makerspace_v2_test FROM makerspace_v2_test_runtime;
GRANT CONNECT ON DATABASE makerspace_v2_test TO makerspace_v2_test_runtime;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO makerspace_v2_test_runtime;

-- Ensure no access to Alembic migration tracking table
REVOKE ALL ON TABLE public.alembic_version FROM makerspace_v2_test_runtime;

-- Append-only tables: SELECT and INSERT only
GRANT SELECT, INSERT ON TABLE
    public.audit_logs,
    public.inventory_movements,
    public.request_reviews,
    public.booking_events,
    public.idempotency_records
TO makerspace_v2_test_runtime;

-- Domain operational tables: SELECT, INSERT, UPDATE only (no DELETE / TRUNCATE)
GRANT SELECT, INSERT, UPDATE ON TABLE
    public.roles,
    public.permissions,
    public.role_permissions,
    public.users,
    public.user_roles,
    public.categories,
    public.resources,
    public.resource_assets,
    public.resource_requests,
    public.resource_request_items,
    public.resource_allocations,
    public.resource_returns,
    public.machine_bookings,
    public.booking_extensions,
    public.damage_reports,
    public.maintenance_records,
    public.projects,
    public.project_members,
    public.project_resources,
    public.notifications,
    public.user_sessions,
    public.rag_documents,
    public.rag_document_versions
TO makerspace_v2_test_runtime;

-- Narrow exception (Phase 7.4.2.2): user_roles is a hard-delete association table
-- with no soft-delete column; admin role removal requires DELETE strictly here.
GRANT DELETE ON TABLE public.user_roles TO makerspace_v2_test_runtime;
