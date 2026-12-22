"""Projects, approval, membership, and planned BOM resource endpoints (Phase 7.4.3)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf, require_permission
from app.core.database import get_db
from app.core.permissions import (
    PERM_PROJECTS_APPROVE,
    PERM_PROJECTS_CREATE,
    PERM_PROJECTS_MANAGE,
    PERM_PROJECTS_READ_ALL,
)
from app.models.identity import User
from app.models.projects import Project, ProjectMember, ProjectResource
from app.schemas.projects import (
    AddMemberRequest,
    AddPlannedResourceRequest,
    ApproveProjectRequest,
    CreateProjectRequest,
    ProjectDetailResponse,
    ProjectListResponse,
    ProjectMemberResponse,
    ProjectResourceResponse,
    ProjectResponse,
    RejectProjectRequest,
    TransferLeadRequest,
    UpdatePlannedResourceRequest,
    UpdateProjectStatusRequest,
)
from app.services.auth import AuthService
from app.services.errors import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.services.projects import ProjectService

router = APIRouter(prefix="/projects", tags=["projects"])


def _has_permission(db: Session, user_id: uuid.UUID, code: str) -> bool:
    _roles, perms = AuthService.get_user_roles_and_permissions(db, user_id=user_id)
    return code in perms


def _require_lead_or_manager(db: Session, project: Project, user: User) -> None:
    if project.lead_id == user.id or _has_permission(db, user.id, PERM_PROJECTS_MANAGE):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Only the project lead or a project manager can perform this action.",
    )


def _require_member_or_manager(db: Session, project: Project, user: User) -> None:
    if (
        project.lead_id == user.id
        or ProjectService.is_active_member(db, project_id=project.id, user_id=user.id)
        or _has_permission(db, user.id, PERM_PROJECTS_MANAGE)
    ):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Insufficient permissions for this project.",
    )


def _map_service_error(db: Session, exc: Exception) -> HTTPException:
    db.rollback()
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, AuthorizationError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, ConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        )
    raise exc


@router.post(
    "",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new project (starts as proposed, pending admin approval)",
)
def create_project(
    payload: CreateProjectRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(require_permission(PERM_PROJECTS_CREATE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ProjectResponse:
    try:
        project = ProjectService.create_project(
            db,
            code=payload.code,
            title=payload.title,
            description=payload.description,
            objectives=payload.objectives,
            lead_id=user.id,
            created_by=user.id,
            start_date=payload.start_date,
            target_end_date=payload.target_end_date,
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_service_error(db, exc) from exc
    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.get(
    "",
    response_model=ProjectListResponse,
    status_code=status.HTTP_200_OK,
    summary="List projects visible to the caller with pagination and filters",
)
def list_projects(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    project_status: str | None = Query(default=None, alias="status", max_length=20),
    lead_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    q: str | None = Query(default=None, max_length=150),
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ProjectListResponse:
    can_read_all = _has_permission(db, user.id, PERM_PROJECTS_READ_ALL)
    rows, total = ProjectService.list_projects(
        db,
        viewer_id=user.id,
        can_read_all=can_read_all,
        limit=limit,
        offset=offset,
        status=project_status,
        lead_id=lead_id,
        search=q,
    )
    db.commit()
    return ProjectListResponse(
        items=[ProjectResponse.model_validate(p) for p in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{project_id}",
    response_model=ProjectDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="View project details, active members, and planned resources",
)
def get_project(
    project_id: uuid.UUID,
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ProjectDetailResponse:
    try:
        project = ProjectService.get_project_by_id(db, project_id=project_id)
    except NotFoundError as exc:
        raise _map_service_error(db, exc) from exc

    can_read_all = _has_permission(db, user.id, PERM_PROJECTS_READ_ALL)
    if (
        not can_read_all
        and project.lead_id != user.id
        and not ProjectService.is_active_member(db, project_id=project.id, user_id=user.id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions to view this project.",
        )

    members = (
        db.execute(
            select(ProjectMember)
            .where(ProjectMember.project_id == project.id, ProjectMember.is_active.is_(True))
            .order_by(ProjectMember.joined_at.asc())
        )
        .scalars()
        .all()
    )
    resources = (
        db.execute(
            select(ProjectResource)
            .where(ProjectResource.project_id == project.id)
            .order_by(ProjectResource.created_at.asc())
        )
        .scalars()
        .all()
    )
    db.commit()
    base = ProjectResponse.model_validate(project).model_dump()
    return ProjectDetailResponse(
        **base,
        members=[ProjectMemberResponse.model_validate(m) for m in members],
        planned_resources=[ProjectResourceResponse.model_validate(r) for r in resources],
    )


@router.post(
    "/{project_id}/approve",
    response_model=ProjectResponse,
    status_code=status.HTTP_200_OK,
    summary="Admin approve a proposed project",
)
def approve_project(
    project_id: uuid.UUID,
    payload: ApproveProjectRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_PROJECTS_APPROVE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ProjectResponse:
    try:
        project = ProjectService.approve_project(
            db, project_id=project_id, actor_id=admin.id, notes=payload.notes
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_service_error(db, exc) from exc
    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.post(
    "/{project_id}/reject",
    response_model=ProjectResponse,
    status_code=status.HTTP_200_OK,
    summary="Admin reject a proposed project (transitions to cancelled)",
)
def reject_project(
    project_id: uuid.UUID,
    payload: RejectProjectRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_PROJECTS_APPROVE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ProjectResponse:
    try:
        project = ProjectService.reject_project(
            db, project_id=project_id, actor_id=admin.id, reason=payload.reason
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_service_error(db, exc) from exc
    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.patch(
    "/{project_id}/status",
    response_model=ProjectResponse,
    status_code=status.HTTP_200_OK,
    summary="Update project lifecycle status (hold, resume, complete, cancel)",
)
def update_project_status(
    project_id: uuid.UUID,
    payload: UpdateProjectStatusRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_PROJECTS_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ProjectResponse:
    try:
        project = ProjectService.update_status(
            db,
            project_id=project_id,
            actor_id=admin.id,
            target_status=payload.status,
            reason=payload.reason,
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_service_error(db, exc) from exc
    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.post(
    "/{project_id}/lead",
    response_model=ProjectResponse,
    status_code=status.HTTP_200_OK,
    summary="Transfer project lead to another active user",
)
def transfer_project_lead(
    project_id: uuid.UUID,
    payload: TransferLeadRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ProjectResponse:
    try:
        project = ProjectService.get_project_by_id(db, project_id=project_id)
        _require_lead_or_manager(db, project, user)
        updated = ProjectService.transfer_lead(
            db,
            project_id=project_id,
            new_lead_id=payload.new_lead_id,
            actor_id=user.id,
            reason=payload.reason,
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_service_error(db, exc) from exc
    db.commit()
    db.refresh(updated)
    return ProjectResponse.model_validate(updated)


@router.post(
    "/{project_id}/members",
    response_model=ProjectMemberResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a non-lead member or supervisor to an open project",
)
def add_project_member(
    project_id: uuid.UUID,
    payload: AddMemberRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ProjectMemberResponse:
    try:
        project = ProjectService.get_project_by_id(db, project_id=project_id)
        _require_lead_or_manager(db, project, user)
        member = ProjectService.add_member(
            db,
            project_id=project_id,
            user_id=payload.user_id,
            assigned_by=user.id,
            role=payload.role,
        )
        db.flush()
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_service_error(db, exc) from exc
    db.commit()
    db.refresh(member)
    return ProjectMemberResponse.model_validate(member)


@router.delete(
    "/{project_id}/members/{member_user_id}",
    response_model=ProjectMemberResponse,
    status_code=status.HTTP_200_OK,
    summary="Soft-remove a non-lead member from an open project",
)
def remove_project_member(
    project_id: uuid.UUID,
    member_user_id: uuid.UUID,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ProjectMemberResponse:
    try:
        project = ProjectService.get_project_by_id(db, project_id=project_id)
        _require_lead_or_manager(db, project, user)
        member = ProjectService.remove_member(
            db,
            project_id=project_id,
            user_id=member_user_id,
            actor_id=user.id,
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_service_error(db, exc) from exc
    db.commit()
    db.refresh(member)
    return ProjectMemberResponse.model_validate(member)


@router.post(
    "/{project_id}/resources",
    response_model=ProjectResourceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a planned BOM resource to an open project",
)
def add_planned_resource(
    project_id: uuid.UUID,
    payload: AddPlannedResourceRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ProjectResourceResponse:
    try:
        project = ProjectService.get_project_by_id(db, project_id=project_id)
        _require_member_or_manager(db, project, user)
        entry = ProjectService.add_planned_resource(
            db,
            project_id=project_id,
            resource_id=payload.resource_id,
            planned_qty=payload.planned_qty,
            added_by=user.id,
            notes=payload.notes,
        )
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Resource is already planned for this project.",
            ) from exc
        raise
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_service_error(db, exc) from exc
    db.commit()
    db.refresh(entry)
    return ProjectResourceResponse.model_validate(entry)


@router.patch(
    "/{project_id}/resources/{resource_id}",
    response_model=ProjectResourceResponse,
    status_code=status.HTTP_200_OK,
    summary="Update planned BOM resource quantity or notes",
)
def update_planned_resource(
    project_id: uuid.UUID,
    resource_id: uuid.UUID,
    payload: UpdatePlannedResourceRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ProjectResourceResponse:
    try:
        project = ProjectService.get_project_by_id(db, project_id=project_id)
        _require_member_or_manager(db, project, user)
        entry = ProjectService.update_planned_resource(
            db,
            project_id=project_id,
            resource_id=resource_id,
            actor_id=user.id,
            planned_qty=payload.planned_qty,
            notes=payload.notes,
            notes_provided="notes" in payload.model_fields_set,
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_service_error(db, exc) from exc
    db.commit()
    db.refresh(entry)
    return ProjectResourceResponse.model_validate(entry)
