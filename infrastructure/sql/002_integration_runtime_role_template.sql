-- Run with psql -X -v ON_ERROR_STOP=1 as the integration owner after migrations.
-- This template does not create roles or set passwords.
BEGIN;

DO $integration_guard$
DECLARE
    owner_id oid;
    runtime_id oid;
    expected text[] := ARRAY[
        'audit_logs',
        'inventory_movements',
        'request_reviews',
        'booking_events',
        'idempotency_records',
        'roles',
        'permissions',
        'role_permissions',
        'users',
        'user_roles',
        'categories',
        'resources',
        'resource_assets',
        'resource_requests',
        'resource_request_items',
        'resource_allocations',
        'resource_returns',
        'machine_bookings',
        'booking_extensions',
        'damage_reports',
        'maintenance_records',
        'projects',
        'project_members',
        'project_resources',
        'notifications',
        'user_sessions',
        'rag_documents',
        'rag_document_versions',
        'alembic_version'
    ];
BEGIN
    IF current_database() <> 'makerspace_v2_integration'
       OR current_user <> 'makerspace_v2_integration_user'
       OR session_user <> 'makerspace_v2_integration_user' THEN
        RAISE EXCEPTION 'Wrong integration database or owner identity';
    END IF;

    SELECT oid INTO STRICT owner_id FROM pg_roles WHERE rolname = session_user
      AND rolcanlogin AND NOT (rolsuper OR rolcreatedb OR rolcreaterole
                               OR rolreplication OR rolbypassrls);
    SELECT oid INTO STRICT runtime_id FROM pg_roles
      WHERE rolname = 'makerspace_v2_integration_runtime' AND rolcanlogin
        AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls);

    IF (SELECT datdba FROM pg_database WHERE datname = current_database()) <> owner_id
       OR EXISTS (SELECT 1 FROM pg_auth_members
                  WHERE member IN (owner_id, runtime_id) OR roleid IN (owner_id, runtime_id))
       OR EXISTS (SELECT 1 FROM pg_shdepend
                  WHERE refclassid = 'pg_authid'::regclass AND refobjid = runtime_id
                    AND deptype = 'o') THEN
        RAISE EXCEPTION 'Unexpected integration ownership or role membership';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_attribute AS a
        JOIN pg_class AS c ON c.oid = a.attrelid
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        CROSS JOIN LATERAL aclexplode(a.attacl) AS acl
        WHERE n.nspname = 'public' AND acl.grantee IN (0, runtime_id)
    ) THEN
        RAISE EXCEPTION 'Unexpected column-level grants for integration runtime or PUBLIC';
    END IF;

    -- btree_gist is preinstalled by the cluster administrator. Keep its
    -- administrator-owned objects outside the application grant boundary.
    IF NOT EXISTS (
        SELECT 1 FROM pg_extension AS e
        JOIN pg_namespace AS n ON n.oid = e.extnamespace
        WHERE e.extname = 'btree_gist' AND n.nspname = 'integration_extensions'
          AND NOT has_schema_privilege(runtime_id, n.oid, 'USAGE')
          AND NOT has_schema_privilege(runtime_id, n.oid, 'CREATE')
          AND NOT EXISTS (
              SELECT 1 FROM aclexplode(coalesce(n.nspacl, acldefault('n', n.nspowner))) AS acl
              WHERE acl.grantee = 0
          )
    ) THEN
        RAISE EXCEPTION 'Expected a private integration btree_gist schema';
    END IF;

    IF EXISTS (
        SELECT 1 FROM unnest(expected) AS wanted(table_name)
        LEFT JOIN pg_class AS c ON c.oid = to_regclass('public.' || wanted.table_name)
        WHERE c.oid IS NULL OR c.relkind <> 'r' OR c.relowner <> owner_id
    ) OR EXISTS (
        SELECT 1 FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
          AND NOT (c.relname = ANY(expected))
    ) OR EXISTS (
        SELECT 1 FROM pg_namespace
        WHERE nspname NOT IN ('public', 'integration_extensions', 'information_schema')
          AND left(nspname, 3) <> 'pg_'
    ) THEN
        RAISE EXCEPTION 'Unexpected integration schema, table inventory, or table owner';
    END IF;
END;
$integration_guard$;

REVOKE ALL ON DATABASE makerspace_v2_integration FROM PUBLIC, makerspace_v2_integration_runtime;
GRANT CONNECT ON DATABASE makerspace_v2_integration TO makerspace_v2_integration_runtime;
REVOKE ALL ON SCHEMA public FROM PUBLIC, makerspace_v2_integration_runtime;
GRANT USAGE ON SCHEMA public TO makerspace_v2_integration_runtime;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, makerspace_v2_integration_runtime;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC, makerspace_v2_integration_runtime;
REVOKE ALL ON ALL ROUTINES IN SCHEMA public FROM PUBLIC, makerspace_v2_integration_runtime;

-- Revoke both global and schema-local defaults for this migration owner.
ALTER DEFAULT PRIVILEGES REVOKE ALL ON TABLES FROM PUBLIC, makerspace_v2_integration_runtime;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON SEQUENCES FROM PUBLIC, makerspace_v2_integration_runtime;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON ROUTINES FROM PUBLIC, makerspace_v2_integration_runtime;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    REVOKE ALL ON TABLES FROM PUBLIC, makerspace_v2_integration_runtime;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    REVOKE ALL ON SEQUENCES FROM PUBLIC, makerspace_v2_integration_runtime;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    REVOKE ALL ON ROUTINES FROM PUBLIC, makerspace_v2_integration_runtime;

DO $integration_routines$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_proc AS p JOIN pg_namespace AS n ON n.oid = p.pronamespace
        CROSS JOIN LATERAL aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) AS acl
        WHERE n.nspname = 'public'
          AND acl.grantee IN (0, 'makerspace_v2_integration_runtime'::regrole::oid)
    ) THEN
        RAISE EXCEPTION 'Unexpected application routine privileges after revocation';
    END IF;
END;
$integration_routines$;

GRANT SELECT, INSERT ON TABLE
    public.audit_logs,
    public.inventory_movements,
    public.request_reviews,
    public.booking_events,
    public.idempotency_records
TO makerspace_v2_integration_runtime;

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
TO makerspace_v2_integration_runtime;

GRANT DELETE ON TABLE public.user_roles TO makerspace_v2_integration_runtime;
-- alembic_version deliberately remains ungranted.
COMMIT;
