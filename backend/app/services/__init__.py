"""Shared application service helpers and transactional domain services."""

from app.services.allocations import AllocationService
from app.services.audit import record_audit_log, sanitize_audit_payload
from app.services.auth import AuthService
from app.services.bookings import BookingService
from app.services.categories import CategoryService
from app.services.damage import DamageReportService
from app.services.errors import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    DuplicateOperationError,
    InactiveUserError,
    InsufficientStockError,
    NotFoundError,
    ServiceError,
    ValidationError,
)
from app.services.guards import (
    assert_asset_bookable,
    lock_assets,
    require_active_user,
    require_open_project,
)
from app.services.inventory import InventoryService, format_idempotency_key
from app.services.maintenance import MaintenanceService
from app.services.notifications import NotificationService, emit_notification
from app.services.projects import ProjectService
from app.services.references import (
    CANONICAL_ENTITY_TYPES,
    CANONICAL_NOTIFICATION_TYPES,
    CANONICAL_REFERENCE_TYPES,
    ENTITY_MODEL_REGISTRY,
    validate_entity_reference,
)
from app.services.requests import RequestService
from app.services.returns import ReturnService
from app.services.users import RoleService, UserService

__all__ = [
    "AllocationService",
    "AuthService",
    "AuthenticationError",
    "AuthorizationError",
    "BookingService",
    "CANONICAL_ENTITY_TYPES",
    "CANONICAL_NOTIFICATION_TYPES",
    "CANONICAL_REFERENCE_TYPES",
    "CategoryService",
    "ConflictError",
    "DamageReportService",
    "DuplicateOperationError",
    "ENTITY_MODEL_REGISTRY",
    "InactiveUserError",
    "InsufficientStockError",
    "InventoryService",
    "MaintenanceService",
    "NotFoundError",
    "NotificationService",
    "ProjectService",
    "RequestService",
    "ReturnService",
    "RoleService",
    "ServiceError",
    "UserService",
    "ValidationError",
    "assert_asset_bookable",
    "emit_notification",
    "format_idempotency_key",
    "lock_assets",
    "record_audit_log",
    "require_active_user",
    "require_open_project",
    "sanitize_audit_payload",
    "validate_entity_reference",
]
