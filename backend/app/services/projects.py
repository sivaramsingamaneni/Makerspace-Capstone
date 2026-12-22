"""Transactional project lifecycle and lead ownership service (Group D / X7, X16, X17)."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.bookings import MachineBooking
from app.models.catalog import Resource
from app.models.projects import Project, ProjectMember, ProjectResource
from app.models.requests import ResourceAllocation
from app.services.audit import record_audit_log
from app.services.errors import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.services.guards import require_active_user, require_open_project
from app.services.notifications import emit_notification

_UNIQUE_VIOLATION_SQLSTATE = "23505"


def _escape_like_pattern(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _is_unique_violation(exc: IntegrityError) -> bool:
    return getattr(exc.orig, "sqlstate", None) == _UNIQUE_VIOLATION_SQLSTATE


def _is_integer_decimal(value: Decimal) -> bool:
    return value == value.to_integral_value()


class ProjectService:
    """Atomic project creation, lead transfers, membership, BOM, and completion guards.

    Never commits independently and never swallows exceptions.
    """

    @staticmethod
    def create_project(
        session: Session,
        *,
        code: str,
        title: str,
        lead_id: uuid.UUID,
        created_by: uuid.UUID,
        description: str | None = None,
        objectives: str | None = None,
        start_date: date | None = None,
        target_end_date: date | None = None,
    ) -> Project:
        """Create a project and its matching active ``lead`` membership atomically (X7)."""
        if not code or not code.strip():
            raise ValidationError("Project code must be non-empty.")
        if not title or not title.strip():
            raise ValidationError("Project title must be non-empty.")
        if start_date is not None and target_end_date is not None and target_end_date < start_date:
            raise ValidationError("target_end_date cannot precede start_date.")

        require_active_user(session, created_by, "Creator")
        require_active_user(session, lead_id, "Lead")

        now = datetime.now(UTC)
        project = Project(
            code=code.strip(),
            title=title.strip(),
            description=description,
            objectives=objectives,
            lead_id=lead_id,
            created_by=created_by,
            status="proposed",
            start_date=start_date,
            target_end_date=target_end_date,
        )
        session.add(project)
        try:
            session.flush()
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise ConflictError("A project with this code already exists.") from exc
            raise

        member = ProjectMember(
            project_id=project.id,
            user_id=lead_id,
            role="lead",
            is_active=True,
            assigned_by=created_by,
            joined_at=now,
        )
        session.add(member)

        record_audit_log(
            session,
            actor_id=created_by,
            action="project.created",
            entity_type="project",
            entity_id=project.id,
            after_data={"code": project.code, "lead_id": str(lead_id), "status": project.status},
        )
        emit_notification(
            session,
            recipient_id=lead_id,
            notification_type="project_lead_assigned",
            title="Project Lead Assigned",
            message=f"You have been assigned as lead for project '{project.title}'.",
            reference_type="project",
            reference_id=project.id,
            dedupe_key=f"project-lead:{project.id}:{lead_id}",
        )
        return project

    @staticmethod
    def transfer_lead(
        session: Session,
        *,
        project_id: uuid.UUID,
        new_lead_id: uuid.UUID,
        actor_id: uuid.UUID,
        reason: str | None = None,
    ) -> Project:
        """Atomically transfer project lead and sync active ``project_members`` rows (X7)."""
        require_active_user(session, actor_id, "Actor")
        require_active_user(session, new_lead_id, "New lead")

        project = require_open_project(session, project_id, for_update=True)
        if project.lead_id == new_lead_id:
            raise ValidationError("new_lead_id is already the current project lead.")

        active_members = (
            session.execute(
                select(ProjectMember)
                .where(
                    ProjectMember.project_id == project.id,
                    ProjectMember.is_active.is_(True),
                )
                .with_for_update()
            )
            .scalars()
            .all()
        )
        now = datetime.now(UTC)
        old_lead_id = project.lead_id

        # Close old active lead membership (and any existing active row for new_lead_id)
        for member in active_members:
            if member.role == "lead" or member.user_id == new_lead_id:
                member.is_active = False
                member.left_at = max(now, member.joined_at)

        project.lead_id = new_lead_id
        session.flush()

        new_member = ProjectMember(
            project_id=project.id,
            user_id=new_lead_id,
            role="lead",
            is_active=True,
            assigned_by=actor_id,
            joined_at=now,
        )
        session.add(new_member)

        record_audit_log(
            session,
            actor_id=actor_id,
            action="project.lead_transferred",
            entity_type="project",
            entity_id=project.id,
            before_data={"lead_id": str(old_lead_id)},
            after_data={"lead_id": str(new_lead_id)},
            reason=reason,
        )
        emit_notification(
            session,
            recipient_id=new_lead_id,
            notification_type="project_lead_assigned",
            title="Project Lead Transferred",
            message=f"You are now the lead for project '{project.title}'.",
            reference_type="project",
            reference_id=project.id,
            dedupe_key=f"project-lead-xfer:{project.id}:{new_lead_id}:{int(now.timestamp())}",
        )
        return project

    @staticmethod
    def add_member(
        session: Session,
        *,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        assigned_by: uuid.UUID,
        role: str = "member",
    ) -> ProjectMember:
        """Add a non-lead member to an open project (use ``transfer_lead`` for leads)."""
        if role == "lead":
            raise ValidationError(
                "Use ProjectService.transfer_lead() to assign or change the project lead."
            )
        if role not in ("supervisor", "member"):
            raise ValidationError(f"Invalid project member role: '{role}'.")
        require_active_user(session, assigned_by, "Assigner")
        require_active_user(session, user_id, "Member")
        project = require_open_project(session, project_id, for_update=True)

        existing = session.execute(
            select(ProjectMember.id).where(
                ProjectMember.project_id == project.id,
                ProjectMember.user_id == user_id,
                ProjectMember.is_active.is_(True),
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError("User is already an active member of this project.")

        member = ProjectMember(
            project_id=project.id,
            user_id=user_id,
            role=role,
            is_active=True,
            assigned_by=assigned_by,
        )
        session.add(member)
        record_audit_log(
            session,
            actor_id=assigned_by,
            action="project_member.added",
            entity_type="project",
            entity_id=project.id,
            after_data={"user_id": str(user_id), "role": role},
        )
        return member

    @staticmethod
    def add_planned_resource(
        session: Session,
        *,
        project_id: uuid.UUID,
        resource_id: uuid.UUID,
        planned_qty: Decimal,
        added_by: uuid.UUID,
        notes: str | None = None,
    ) -> ProjectResource:
        """Add a planned BOM resource entry to an open project (X16)."""
        if planned_qty <= 0:
            raise ValidationError("planned_qty must be greater than zero.")
        require_active_user(session, added_by, "User")
        project = require_open_project(session, project_id, for_update=True)

        resource = session.execute(
            select(Resource).where(Resource.id == resource_id)
        ).scalar_one_or_none()
        if resource is None:
            raise NotFoundError(f"Resource '{resource_id}' not found.")
        if resource.resource_type != "consumable" and not _is_integer_decimal(planned_qty):
            raise ValidationError("Non-consumable planned_qty must be an integer.")

        entry = ProjectResource(
            project_id=project.id,
            resource_id=resource.id,
            resource_type=resource.resource_type,
            planned_qty=planned_qty,
            notes=notes,
            added_by=added_by,
        )
        session.add(entry)
        record_audit_log(
            session,
            actor_id=added_by,
            action="project_resource.added",
            entity_type="project",
            entity_id=project.id,
            after_data={"resource_id": str(resource.id), "planned_qty": str(planned_qty)},
        )
        return entry

    @staticmethod
    def complete_project(
        session: Session,
        *,
        project_id: uuid.UUID,
        actor_id: uuid.UUID,
        completed_at: datetime | None = None,
    ) -> Project:
        """Complete a project only when zero active allocations and bookings remain (X16)."""
        require_active_user(session, actor_id, "Actor")
        project = require_open_project(session, project_id, for_update=True)

        open_alloc = session.execute(
            select(ResourceAllocation.id).where(
                ResourceAllocation.project_id == project.id,
                ResourceAllocation.status.in_(("active", "partially_returned")),
            )
        ).first()
        if open_alloc is not None:
            raise ConflictError(
                "Project cannot be completed while active or partially returned allocations exist."
            )

        open_booking = session.execute(
            select(MachineBooking.id).where(
                MachineBooking.project_id == project.id,
                MachineBooking.status.in_(("approved", "checked_in")),
            )
        ).first()
        if open_booking is not None:
            raise ConflictError(
                "Project cannot be completed while approved or checked-in bookings exist."
            )

        prev_status = project.status
        project.status = "completed"
        project.completed_at = completed_at or datetime.now(UTC)

        record_audit_log(
            session,
            actor_id=actor_id,
            action="project.completed",
            entity_type="project",
            entity_id=project.id,
            before_data={"status": prev_status},
            after_data={"status": "completed"},
        )
        emit_notification(
            session,
            recipient_id=project.lead_id,
            notification_type="project_completed",
            title="Project Completed",
            message=f"Project '{project.title}' has been marked completed.",
            reference_type="project",
            reference_id=project.id,
            dedupe_key=f"project-completed:{project.id}",
        )
        return project

    @staticmethod
    def cancel_project(
        session: Session,
        *,
        project_id: uuid.UUID,
        actor_id: uuid.UUID,
        reason: str | None = None,
        cancelled_at: datetime | None = None,
    ) -> Project:
        """Cancel an open project and record terminal timestamp."""
        require_active_user(session, actor_id, "Actor")
        project = require_open_project(session, project_id, for_update=True)

        prev_status = project.status
        project.status = "cancelled"
        project.cancelled_at = cancelled_at or datetime.now(UTC)

        record_audit_log(
            session,
            actor_id=actor_id,
            action="project.cancelled",
            entity_type="project",
            entity_id=project.id,
            before_data={"status": prev_status},
            after_data={"status": "cancelled"},
            reason=reason,
        )
        return project

    @staticmethod
    def get_project_by_id(session: Session, *, project_id: uuid.UUID) -> Project:
        project = session.execute(
            select(Project).where(Project.id == project_id)
        ).scalar_one_or_none()
        if project is None:
            raise NotFoundError(f"Project '{project_id}' not found.")
        return project

    @staticmethod
    def is_active_member(
        session: Session,
        *,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> bool:
        row = session.execute(
            select(ProjectMember.id).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user_id,
                ProjectMember.is_active.is_(True),
            )
        ).scalar_one_or_none()
        return row is not None

    @staticmethod
    def list_projects(
        session: Session,
        *,
        viewer_id: uuid.UUID,
        can_read_all: bool,
        limit: int = 20,
        offset: int = 0,
        status: str | None = None,
        lead_id: uuid.UUID | None = None,
        search: str | None = None,
    ) -> tuple[list[Project], int]:
        """List projects with pagination, filters, and LIKE-escaped search."""
        stmt = select(Project)
        count_stmt = select(func.count(func.distinct(Project.id))).select_from(Project)

        if not can_read_all:
            member_subq = select(ProjectMember.project_id).where(
                ProjectMember.user_id == viewer_id,
                ProjectMember.is_active.is_(True),
            )
            vis_cond = or_(Project.lead_id == viewer_id, Project.id.in_(member_subq))
            stmt = stmt.where(vis_cond)
            count_stmt = count_stmt.where(vis_cond)

        if status is not None and status.strip():
            clean_status = status.strip()
            stmt = stmt.where(Project.status == clean_status)
            count_stmt = count_stmt.where(Project.status == clean_status)

        if lead_id is not None:
            stmt = stmt.where(Project.lead_id == lead_id)
            count_stmt = count_stmt.where(Project.lead_id == lead_id)

        if search is not None and search.strip():
            escaped = _escape_like_pattern(search.strip())
            pattern = f"%{escaped}%"
            s_cond = or_(
                Project.code.ilike(pattern, escape="\\"),
                Project.title.ilike(pattern, escape="\\"),
            )
            stmt = stmt.where(s_cond)
            count_stmt = count_stmt.where(s_cond)

        total = int(session.execute(count_stmt).scalar_one())
        rows = (
            session.execute(
                stmt.order_by(Project.created_at.desc(), Project.id.asc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        return list(rows), total

    @staticmethod
    def approve_project(
        session: Session,
        *,
        project_id: uuid.UUID,
        actor_id: uuid.UUID,
        notes: str | None = None,
    ) -> Project:
        """Approve a proposed project (``proposed`` -> ``active``); blocks self-approval."""
        require_active_user(session, actor_id, "Approver")
        project = require_open_project(session, project_id, for_update=True)
        if project.status != "proposed":
            raise ConflictError(
                f"Only 'proposed' projects can be approved (current: '{project.status}')."
            )
        if actor_id in (project.created_by, project.lead_id):
            raise AuthorizationError("Project creators and leads cannot approve their own project.")

        project.status = "active"
        session.flush()
        record_audit_log(
            session,
            actor_id=actor_id,
            action="project.approved",
            entity_type="project",
            entity_id=project.id,
            before_data={"status": "proposed"},
            after_data={"status": "active"},
            reason=notes,
        )
        return project

    @staticmethod
    def reject_project(
        session: Session,
        *,
        project_id: uuid.UUID,
        actor_id: uuid.UUID,
        reason: str | None = None,
    ) -> Project:
        """Reject a proposed project (``proposed`` -> ``cancelled``); blocks self-rejection."""
        require_active_user(session, actor_id, "Reviewer")
        project = require_open_project(session, project_id, for_update=True)
        if project.status != "proposed":
            raise ConflictError(
                f"Only 'proposed' projects can be rejected (current: '{project.status}')."
            )
        if actor_id in (project.created_by, project.lead_id):
            raise AuthorizationError("Project creators and leads cannot reject their own project.")

        project.status = "cancelled"
        project.cancelled_at = datetime.now(UTC)
        session.flush()
        record_audit_log(
            session,
            actor_id=actor_id,
            action="project.rejected",
            entity_type="project",
            entity_id=project.id,
            before_data={"status": "proposed"},
            after_data={"status": "cancelled"},
            reason=reason,
        )
        return project

    @staticmethod
    def update_status(
        session: Session,
        *,
        project_id: uuid.UUID,
        actor_id: uuid.UUID,
        target_status: str,
        reason: str | None = None,
    ) -> Project:
        """Transition an open project across allowed lifecycle states."""
        if target_status == "completed":
            return ProjectService.complete_project(
                session, project_id=project_id, actor_id=actor_id
            )
        if target_status == "cancelled":
            return ProjectService.cancel_project(
                session, project_id=project_id, actor_id=actor_id, reason=reason
            )

        require_active_user(session, actor_id, "Actor")
        project = require_open_project(session, project_id, for_update=True)
        allowed = {
            "active": ("on_hold",),
            "on_hold": ("active",),
        }
        if target_status not in allowed.get(project.status, ()):
            raise ConflictError(
                f"Invalid project status transition: '{project.status}' -> '{target_status}'."
            )

        prev = project.status
        project.status = target_status
        session.flush()
        record_audit_log(
            session,
            actor_id=actor_id,
            action="project.status_updated",
            entity_type="project",
            entity_id=project.id,
            before_data={"status": prev},
            after_data={"status": target_status},
            reason=reason,
        )
        return project

    @staticmethod
    def remove_member(
        session: Session,
        *,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        actor_id: uuid.UUID,
    ) -> ProjectMember:
        """Soft-deactivate a non-lead member from an open project (no DELETE required)."""
        require_active_user(session, actor_id, "Actor")
        project = require_open_project(session, project_id, for_update=True)

        member = session.execute(
            select(ProjectMember)
            .where(
                ProjectMember.project_id == project.id,
                ProjectMember.user_id == user_id,
                ProjectMember.is_active.is_(True),
            )
            .with_for_update()
        ).scalar_one_or_none()
        if member is None:
            raise NotFoundError("Active project membership not found.")
        if member.role == "lead":
            raise ConflictError(
                "Cannot remove the active project lead; transfer leadership first."
            )

        now = datetime.now(UTC)
        member.is_active = False
        member.left_at = max(now, member.joined_at)
        session.flush()
        record_audit_log(
            session,
            actor_id=actor_id,
            action="project_member.removed",
            entity_type="project",
            entity_id=project.id,
            before_data={"user_id": str(user_id), "role": member.role, "is_active": True},
            after_data={"user_id": str(user_id), "is_active": False},
        )
        return member

    @staticmethod
    def update_planned_resource(
        session: Session,
        *,
        project_id: uuid.UUID,
        resource_id: uuid.UUID,
        actor_id: uuid.UUID,
        planned_qty: Decimal | None = None,
        notes: str | None = None,
        notes_provided: bool = False,
    ) -> ProjectResource:
        """Update planned BOM quantity/notes on an open project."""
        require_active_user(session, actor_id, "Actor")
        project = require_open_project(session, project_id, for_update=True)
        entry = session.execute(
            select(ProjectResource)
            .where(
                ProjectResource.project_id == project.id,
                ProjectResource.resource_id == resource_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if entry is None:
            raise NotFoundError("Planned project resource not found.")

        before = {"planned_qty": str(entry.planned_qty), "notes": entry.notes}
        if planned_qty is not None:
            if planned_qty <= 0:
                raise ValidationError("planned_qty must be greater than zero.")
            if entry.resource_type != "consumable" and not _is_integer_decimal(planned_qty):
                raise ValidationError("Non-consumable planned_qty must be an integer.")
            entry.planned_qty = planned_qty
        if notes_provided:
            entry.notes = notes.strip() if notes and notes.strip() else None

        session.flush()
        record_audit_log(
            session,
            actor_id=actor_id,
            action="project_resource.updated",
            entity_type="project",
            entity_id=project.id,
            before_data=before,
            after_data={"planned_qty": str(entry.planned_qty), "notes": entry.notes},
        )
        return entry
