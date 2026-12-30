"""Domain exceptions raised by Makerspace V2 transactional services."""

from fastapi import HTTPException

# Candidate W04 stable machine-readable error codes (pending final joint API freeze).
ERR_STALE_INVENTORY_REVISION = "STALE_INVENTORY_REVISION"
ERR_IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
ERR_LEGACY_RECONCILIATION_REQUIRED = "LEGACY_RECONCILIATION_REQUIRED"
ERR_INACTIVE_RESOURCE = "INACTIVE_RESOURCE"
ERR_LIFECYCLE_CONFLICT = "LIFECYCLE_CONFLICT"
ERR_INSUFFICIENT_STOCK = "INSUFFICIENT_STOCK"
ERR_DUPLICATE_IDENTIFIER = "DUPLICATE_IDENTIFIER"
ERR_CATEGORY_DEPENDENCY = "CATEGORY_DEPENDENCY"
ERR_UNIT_IMMUTABLE = "UNIT_IMMUTABLE"
ERR_CATEGORY_CYCLE = "CATEGORY_CYCLE"
ERR_VALIDATION_ERROR = "VALIDATION_ERROR"
ERR_PERMISSION_DENIED = "PERMISSION_DENIED"
ERR_CSRF_INVALID = "CSRF_INVALID"
ERR_ORIGIN_REJECTED = "ORIGIN_REJECTED"


class CodedHTTPException(HTTPException):
    """HTTPException carrying an additive top-level machine-readable ``code`` field."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        code: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.code = code


class ServiceError(Exception):
    """Base error for all application service failures."""

    default_code: str | None = None

    def __init__(self, message: str = "", *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code if code is not None else self.default_code


class NotFoundError(ServiceError):
    """Raised when a required domain record does not exist."""


class ValidationError(ServiceError):
    """Raised when a business rule or input constraint is violated."""


class InactiveUserError(ValidationError):
    """Raised when an inactive user attempts a human-initiated operation."""


class InventoryBalanceBoundsError(ValidationError):
    """A prospective inventory balance cannot be represented in storage."""


class ConflictError(ServiceError):
    """Raised when an operation conflicts with current state or stock."""


class InsufficientStockError(ConflictError):
    """Raised when available resource quantity cannot satisfy the request."""

    default_code = ERR_INSUFFICIENT_STOCK


class DuplicateOperationError(ConflictError):
    """Raised when an idempotency key has already been recorded."""

    default_code = ERR_IDEMPOTENCY_KEY_REUSED


class AuthenticationError(ServiceError):
    """Raised for authentication failures without exposing account existence or internals."""

    def __init__(self, message: str = "Invalid email or password.") -> None:
        super().__init__(message)


class AuthorizationError(ServiceError):
    """Raised when an authenticated actor lacks authority for an operation."""

    def __init__(self, message: str = "Insufficient permissions.") -> None:
        super().__init__(message)
