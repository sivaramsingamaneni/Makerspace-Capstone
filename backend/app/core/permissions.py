"""Canonical dot-separated RBAC permission codes for Makerspace V2."""

PERM_USERS_READ = "users.read"
PERM_USERS_CREATE = "users.create"
PERM_USERS_MANAGE_STATUS = "users.manage_status"
PERM_ROLES_READ = "roles.read"
PERM_ROLES_ASSIGN = "roles.assign"

PERM_PROJECTS_CREATE = "projects.create"
PERM_PROJECTS_READ_ALL = "projects.read_all"
PERM_PROJECTS_APPROVE = "projects.approve"
PERM_PROJECTS_MANAGE = "projects.manage"

PERM_REQUESTS_CREATE = "requests.create"
PERM_REQUESTS_READ_ALL = "requests.read_all"
PERM_REQUESTS_REVIEW = "requests.review"
PERM_ALLOCATIONS_MANAGE = "allocations.manage"
PERM_RETURNS_RECORD = "returns.record"
PERM_INVENTORY_BROWSE = "inventory.browse"
PERM_INVENTORY_READ = "inventory.read"
PERM_INVENTORY_MANAGE = "inventory.manage"

PERM_BOOKINGS_CREATE = "bookings.create"
PERM_BOOKINGS_READ_ALL = "bookings.read_all"
PERM_BOOKINGS_MANAGE = "bookings.manage"
PERM_DAMAGE_REPORT = "damage.report"
PERM_DAMAGE_MANAGE = "damage.manage"
PERM_MAINTENANCE_MANAGE = "maintenance.manage"

PERM_AUDIT_READ = "audit.read"
PERM_REPORTS_READ = "reports.read"

PERM_DOCUMENTS_READ = "documents.read"
PERM_DOCUMENTS_MANAGE = "documents.manage"

USER_RBAC_PERMISSIONS: tuple[str, ...] = (
    PERM_USERS_READ,
    PERM_USERS_CREATE,
    PERM_USERS_MANAGE_STATUS,
    PERM_ROLES_READ,
    PERM_ROLES_ASSIGN,
)

PROJECT_PERMISSIONS: tuple[str, ...] = (
    PERM_PROJECTS_CREATE,
    PERM_PROJECTS_READ_ALL,
    PERM_PROJECTS_APPROVE,
    PERM_PROJECTS_MANAGE,
)

WORKFLOW_PERMISSIONS: tuple[str, ...] = (
    PERM_REQUESTS_CREATE,
    PERM_REQUESTS_READ_ALL,
    PERM_REQUESTS_REVIEW,
    PERM_ALLOCATIONS_MANAGE,
    PERM_RETURNS_RECORD,
    PERM_INVENTORY_BROWSE,
    PERM_INVENTORY_READ,
    PERM_INVENTORY_MANAGE,
)

OPERATIONS_PERMISSIONS: tuple[str, ...] = (
    PERM_BOOKINGS_CREATE,
    PERM_BOOKINGS_READ_ALL,
    PERM_BOOKINGS_MANAGE,
    PERM_DAMAGE_REPORT,
    PERM_DAMAGE_MANAGE,
    PERM_MAINTENANCE_MANAGE,
)

REPORTING_PERMISSIONS: tuple[str, ...] = (
    PERM_AUDIT_READ,
    PERM_REPORTS_READ,
)

DOCUMENT_PERMISSIONS: tuple[str, ...] = (
    PERM_DOCUMENTS_READ,
    PERM_DOCUMENTS_MANAGE,
)

ADMIN_ACCESS_PERMISSIONS: frozenset[str] = frozenset(
    {
        PERM_USERS_MANAGE_STATUS,
        PERM_ROLES_ASSIGN,
    }
)
