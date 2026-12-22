"""Domain exceptions raised by Makerspace V2 transactional services."""


class ServiceError(Exception):
    """Base error for all application service failures."""


class NotFoundError(ServiceError):
    """Raised when a required domain record does not exist."""


class ValidationError(ServiceError):
    """Raised when a business rule or input constraint is violated."""


class InactiveUserError(ValidationError):
    """Raised when an inactive user attempts a human-initiated operation."""


class ConflictError(ServiceError):
    """Raised when an operation conflicts with current state or stock."""


class InsufficientStockError(ConflictError):
    """Raised when available resource quantity cannot satisfy the request."""


class DuplicateOperationError(ConflictError):
    """Raised when an idempotency key has already been recorded."""


class AuthenticationError(ServiceError):
    """Raised for authentication failures without exposing account existence or internals."""

    def __init__(self, message: str = "Invalid email or password.") -> None:
        super().__init__(message)


class AuthorizationError(ServiceError):
    """Raised when an authenticated actor lacks authority for an operation."""

    def __init__(self, message: str = "Insufficient permissions.") -> None:
        super().__init__(message)
