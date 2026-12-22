"""Read-only role and permission listing endpoints (Phase 7.4.2.2)."""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.database import get_db
from app.core.permissions import PERM_ROLES_READ
from app.models.identity import User
from app.schemas.users import PermissionResponse, RoleResponse
from app.services.users import RoleService

router = APIRouter(tags=["roles"])


@router.get(
    "/roles",
    response_model=list[RoleResponse],
    status_code=status.HTTP_200_OK,
    summary="List all RBAC roles and their assigned permission codes",
)
def list_roles(
    _admin: User = Depends(require_permission(PERM_ROLES_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> list[RoleResponse]:
    rows = RoleService.list_roles_with_permissions(db)
    db.commit()
    return [
        RoleResponse(
            id=role.id,
            name=role.name,
            description=role.description,
            created_at=role.created_at,
            permissions=perms,
        )
        for role, perms in rows
    ]


@router.get(
    "/permissions",
    response_model=list[PermissionResponse],
    status_code=status.HTTP_200_OK,
    summary="List all RBAC permissions",
)
def list_permissions(
    _admin: User = Depends(require_permission(PERM_ROLES_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> list[PermissionResponse]:
    perms = RoleService.list_permissions(db)
    db.commit()
    return [PermissionResponse.model_validate(p) for p in perms]
