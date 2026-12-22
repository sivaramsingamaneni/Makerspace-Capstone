"""Project, project membership, and planned project resource SQLAlchemy 2.x models."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

PROJECT_STATUSES = ("proposed", "active", "on_hold", "completed", "cancelled")
PROJECT_MEMBER_ROLES = ("lead", "supervisor", "member")


class Project(Base):
    """Makerspace project header with single authoritative lead and lifecycle status."""

    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint("length(btrim(code)) > 0", name="code_non_empty"),
        CheckConstraint("length(btrim(title)) > 0", name="title_non_empty"),
        CheckConstraint(
            "status IN ('proposed', 'active', 'on_hold', 'completed', 'cancelled')",
            name="valid_status",
        ),
        CheckConstraint(
            "target_end_date IS NULL OR start_date IS NULL OR target_end_date >= start_date",
            name="valid_date_range",
        ),
        CheckConstraint(
            "status <> 'completed' OR completed_at IS NOT NULL",
            name="completed_requires_timestamp",
        ),
        CheckConstraint(
            "status <> 'cancelled' OR cancelled_at IS NOT NULL",
            name="cancelled_requires_timestamp",
        ),
        CheckConstraint(
            "NOT (completed_at IS NOT NULL AND cancelled_at IS NOT NULL)",
            name="terminal_timestamps_mutually_exclusive",
        ),
        Index("ix_projects_lead_status", "lead_id", "status"),
        Index("ix_projects_status_created_at", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    objectives: Mapped[str | None] = mapped_column(Text, nullable=True)
    lead_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="proposed",
        server_default=text("'proposed'"),
    )
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    target_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    members: Mapped[list["ProjectMember"]] = relationship(
        back_populates="project",
        passive_deletes=True,
    )
    planned_resources: Mapped[list["ProjectResource"]] = relationship(
        back_populates="project",
        passive_deletes=True,
    )


class ProjectMember(Base):
    """Project team membership with leave/rejoin history and single active lead."""

    __tablename__ = "project_members"
    __table_args__ = (
        CheckConstraint("role IN ('lead', 'supervisor', 'member')", name="valid_role"),
        CheckConstraint(
            "(is_active = TRUE AND left_at IS NULL) OR (is_active = FALSE AND left_at IS NOT NULL)",
            name="active_state_consistency",
        ),
        CheckConstraint("left_at IS NULL OR left_at >= joined_at", name="left_after_joined"),
        Index(
            "uq_project_members_active_user",
            "project_id",
            "user_id",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        Index(
            "uq_project_members_active_lead",
            "project_id",
            unique=True,
            postgresql_where=text("role = 'lead' AND is_active = true"),
        ),
        Index("ix_project_members_user_active", "user_id", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(
        String(25),
        nullable=False,
        default="member",
        server_default=text("'member'"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    assigned_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped["Project"] = relationship(back_populates="members")


class ProjectResource(Base):
    """Planned project resource requirement (BOM only — not stock or allocations)."""

    __tablename__ = "project_resources"
    __table_args__ = (
        UniqueConstraint("project_id", "resource_id", name="uq_project_resources_project_resource"),
        ForeignKeyConstraint(
            ["resource_id", "resource_type"],
            ["resources.id", "resources.resource_type"],
            name="fk_project_resources_resource_type",
            ondelete="RESTRICT",
        ),
        CheckConstraint("planned_qty > 0", name="planned_qty_positive"),
        CheckConstraint(
            "resource_type = 'consumable' OR planned_qty = trunc(planned_qty)",
            name="non_consumable_integer_qty",
        ),
        Index("ix_project_resources_resource_id", "resource_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(20), nullable=False)
    planned_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    added_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    project: Mapped["Project"] = relationship(back_populates="planned_resources")
