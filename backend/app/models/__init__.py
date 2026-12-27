"""SQLAlchemy ORM model registry for Makerspace V2."""

from app.models.audit import AuditLog
from app.models.bookings import BookingEvent, BookingExtension, MachineBooking
from app.models.catalog import Category, Resource, ResourceAsset
from app.models.documents import RagDocument, RagDocumentVersion
from app.models.identity import Permission, Role, RolePermission, User, UserRole, UserSession
from app.models.inventory import IdempotencyRecord, InventoryMovement
from app.models.maintenance import DamageReport, MaintenanceRecord
from app.models.notifications import Notification
from app.models.projects import Project, ProjectMember, ProjectResource
from app.models.requests import (
    RequestReview,
    ResourceAllocation,
    ResourceRequest,
    ResourceRequestItem,
    ResourceReturn,
)

__all__ = [
    "AuditLog",
    "BookingEvent",
    "BookingExtension",
    "Category",
    "DamageReport",
    "IdempotencyRecord",
    "InventoryMovement",
    "MachineBooking",
    "MaintenanceRecord",
    "Notification",
    "Permission",
    "Project",
    "ProjectMember",
    "ProjectResource",
    "RagDocument",
    "RagDocumentVersion",
    "RequestReview",
    "Resource",
    "ResourceAllocation",
    "ResourceAsset",
    "ResourceRequest",
    "ResourceRequestItem",
    "ResourceReturn",
    "Role",
    "RolePermission",
    "User",
    "UserRole",
    "UserSession",
]
