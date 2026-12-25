"""RAG document metadata and version history SQLAlchemy 2.x models (Phase 9.1)."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CHAR,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

DOCUMENT_CATEGORIES = ("manual", "sop", "safety", "maintenance", "policy", "general")
DOCUMENT_ACCESS_SCOPES = ("institution",)
DOCUMENT_FORMATS = ("pdf", "docx", "txt")
DOCUMENT_STATUSES = ("pending", "processing", "completed", "failed")


class RagDocument(Base):
    """Logical approved Makerspace document header with soft-delete and versioning."""

    __tablename__ = "rag_documents"
    __table_args__ = (
        CheckConstraint("length(btrim(title)) > 0", name="title_non_empty"),
        CheckConstraint(
            "category IN ('manual', 'sop', 'safety', 'maintenance', 'policy', 'general')",
            name="valid_category",
        ),
        CheckConstraint(
            "access_scope IN ('institution')",
            name="valid_access_scope",
        ),
        CheckConstraint("current_version >= 0", name="non_negative_version"),
        CheckConstraint(
            "(is_active = TRUE AND deleted_at IS NULL AND deleted_by IS NULL) "
            "OR (is_active = FALSE AND deleted_at IS NOT NULL AND deleted_by IS NOT NULL)",
            name="active_delete_consistency",
        ),
        Index("ix_rag_documents_active_category", "is_active", "category"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="general",
        server_default=text("'general'"),
    )
    access_scope: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="institution",
        server_default=text("'institution'"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    current_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    deleted_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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

    versions: Mapped[list["RagDocumentVersion"]] = relationship(
        back_populates="document",
        passive_deletes=True,
    )


class RagDocumentVersion(Base):
    """Immutable version record storing safe storage reference and extracted text."""

    __tablename__ = "rag_document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version_number", name="uq_rag_doc_ver_doc_num"),
        UniqueConstraint("document_id", "content_sha256", name="uq_rag_doc_ver_doc_sha256"),
        CheckConstraint("version_number > 0", name="positive_version_number"),
        CheckConstraint("file_format IN ('pdf', 'docx', 'txt')", name="valid_file_format"),
        CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'", name="content_sha256_hex64"),
        CheckConstraint("size_bytes > 0", name="positive_size_bytes"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'failed')",
            name="valid_status",
        ),
        CheckConstraint("page_count IS NULL OR page_count >= 0", name="non_negative_page_count"),
        Index("ix_rag_document_versions_doc_status", "document_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("rag_documents.id", ondelete="RESTRICT"),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_format: Mapped[str] = mapped_column(String(10), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    content_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extracted_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    extraction_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    document: Mapped["RagDocument"] = relationship(back_populates="versions")
