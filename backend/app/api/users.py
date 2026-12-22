"""Authenticated self-profile and admin user management endpoints (Phase 7.4.2.2)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf, require_permission
from app.core.database import get_db
from app.core.permissions import (
    PERM_ROLES_ASSIGN,
    PERM_USERS_CREATE,
    PERM_USERS_MANAGE_STATUS,
    PERM_USERS_READ,
)
from app.models.identity import User
from app.schemas.users import (
    AdminUserResponse,
    AssignRoleRequest,
    CreateUserRequest,
    RoleRemovalResponse,
    UpdateSelfProfileRequest,
    UpdateUserStatusRequest,
    UserListResponse,
    UserProfileResponse,
    UserRoleAssignmentResponse,
    UserStatusResponse,
)
from app.services.auth import AuthService
from app.services.errors import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.services.users import RoleService, UserService

router = APIRouter(prefix="/users", tags=["users"])


def _to_admin_user_response(user: User, roles: list[str]) -> AdminUserResponse:
    base = UserProfileResponse.model_validate(user).model_dump()
    return AdminUserResponse(**base, roles=roles)


@router.get(
    "/me",
    response_model=UserProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve the authenticated user's profile",
)
def get_my_profile(
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> UserProfileResponse:
    db.commit()
    return UserProfileResponse.model_validate(user)


@router.patch(
    "/me",
    response_model=UserProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Update allowlisted self-profile fields (full_name, department)",
)
def update_my_profile(
    payload: UpdateSelfProfileRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> UserProfileResponse:
    try:
        updated = UserService.update_self_profile(
            db,
            user=user,
            full_name=payload.full_name,
            department=payload.department,
            department_provided="department" in payload.model_fields_set,
        )
    except ValidationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    db.commit()
    db.refresh(updated)
    return UserProfileResponse.model_validate(updated)


@router.get(
    "",
    response_model=UserListResponse,
    status_code=status.HTTP_200_OK,
    summary="Admin paginated user list with optional filters",
)
def list_users(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    is_active: bool | None = Query(default=None),
    role: str | None = Query(default=None, max_length=50),
    q: str | None = Query(default=None, max_length=150),
    _admin: User = Depends(require_permission(PERM_USERS_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> UserListResponse:
    rows, total = UserService.list_users(
        db,
        limit=limit,
        offset=offset,
        is_active=is_active,
        role_name=role,
        search=q,
    )
    db.commit()
    return UserListResponse(
        items=[_to_admin_user_response(u, roles) for u, roles in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{user_id}",
    response_model=AdminUserResponse,
    status_code=status.HTTP_200_OK,
    summary="Admin fetch single user with assigned roles",
)
def get_user(
    user_id: uuid.UUID,
    _admin: User = Depends(require_permission(PERM_USERS_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AdminUserResponse:
    try:
        target = UserService.get_user_by_id(db, user_id=user_id)
    except NotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    roles, _perms = AuthService.get_user_roles_and_permissions(db, user_id=target.id)
    db.commit()
    return _to_admin_user_response(target, roles)


@router.post(
    "",
    response_model=UserProfileResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Admin create a new active user account",
)
def create_user(
    payload: CreateUserRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_USERS_CREATE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> UserProfileResponse:
    try:
        created = UserService.create_user(
            db,
            actor_id=admin.id,
            email=payload.email,
            full_name=payload.full_name,
            password=payload.password,
            student_or_staff_id=payload.student_or_staff_id,
            department=payload.department,
        )
    except ConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValidationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    db.commit()
    db.refresh(created)
    return UserProfileResponse.model_validate(created)


@router.patch(
    "/{user_id}/status",
    response_model=UserStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="Admin activate or deactivate a user (deactivation revokes all active sessions)",
)
def update_user_status(
    user_id: uuid.UUID,
    payload: UpdateUserStatusRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_USERS_MANAGE_STATUS)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> UserStatusResponse:
    try:
        updated, revoked_count = UserService.set_user_status(
            db,
            actor_id=admin.id,
            target_user_id=user_id,
            is_active=payload.is_active,
            reason=payload.reason,
        )
    except NotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AuthorizationError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValidationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    db.commit()
    db.refresh(updated)
    return UserStatusResponse(
        user=UserProfileResponse.model_validate(updated),
        sessions_revoked=revoked_count,
    )


@router.post(
    "/{user_id}/roles",
    response_model=UserRoleAssignmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Admin assign an existing role to a user",
)
def assign_role_to_user(
    user_id: uuid.UUID,
    payload: AssignRoleRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_ROLES_ASSIGN)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> UserRoleAssignmentResponse:
    try:
        assignment, role = RoleService.assign_role(
            db,
            actor_id=admin.id,
            target_user_id=user_id,
            role_id=payload.role_id,
        )
    except NotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AuthorizationError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    db.commit()
    db.refresh(assignment)
    return UserRoleAssignmentResponse(
        user_id=assignment.user_id,
        role_id=assignment.role_id,
        role_name=role.name,
        assigned_by=assignment.assigned_by,
        assigned_at=assignment.assigned_at,
    )


@router.delete(
    "/{user_id}/roles/{role_id}",
    response_model=RoleRemovalResponse,
    status_code=status.HTTP_200_OK,
    summary="Admin remove a role assignment from a user",
)
def remove_role_from_user(
    user_id: uuid.UUID,
    role_id: uuid.UUID,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_ROLES_ASSIGN)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> RoleRemovalResponse:
    try:
        role = RoleService.remove_role(
            db,
            actor_id=admin.id,
            target_user_id=user_id,
            role_id=role_id,
        )
    except NotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AuthorizationError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    db.commit()
    return RoleRemovalResponse(
        user_id=user_id,
        role_id=role.id,
        role_name=role.name,
    )
