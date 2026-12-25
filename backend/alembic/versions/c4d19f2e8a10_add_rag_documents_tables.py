"""Add rag_documents and rag_document_versions tables (Phase 9.1).

Revision ID: c4d19f2e8a10
Revises: 9a9a7e530518
Create Date: 2026-12-25 18:18:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c4d19f2e8a10"
down_revision: str | None = "9a9a7e530518"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rag_documents",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column(
            "category",
            sa.String(length=50),
            server_default=sa.text("'general'"),
            nullable=False,
        ),
        sa.Column(
            "access_scope",
            sa.String(length=30),
            server_default=sa.text("'institution'"),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "current_version",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("deleted_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(is_active = TRUE AND deleted_at IS NULL AND deleted_by IS NULL) "
            "OR (is_active = FALSE AND deleted_at IS NOT NULL AND deleted_by IS NOT NULL)",
            name=op.f("ck_rag_documents_active_delete_consistency"),
        ),
        sa.CheckConstraint(
            "access_scope IN ('institution')",
            name=op.f("ck_rag_documents_valid_access_scope"),
        ),
        sa.CheckConstraint(
            "category IN ('manual', 'sop', 'safety', 'maintenance', 'policy', 'general')",
            name=op.f("ck_rag_documents_valid_category"),
        ),
        sa.CheckConstraint(
            "current_version >= 0",
            name=op.f("ck_rag_documents_non_negative_version"),
        ),
        sa.CheckConstraint(
            "length(btrim(title)) > 0",
            name=op.f("ck_rag_documents_title_non_empty"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_rag_documents_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["deleted_by"],
            ["users.id"],
            name=op.f("fk_rag_documents_deleted_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rag_documents")),
    )
    op.create_index(
        "ix_rag_documents_active_category",
        "rag_documents",
        ["is_active", "category"],
        unique=False,
    )

    op.create_table(
        "rag_document_versions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("file_format", sa.String(length=10), nullable=False),
        sa.Column("storage_key", sa.String(length=160), nullable=False),
        sa.Column("content_sha256", sa.CHAR(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("extracted_text", sa.Text(), nullable=True),
        sa.Column("extraction_error_code", sa.String(length=64), nullable=True),
        sa.Column("uploaded_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_rag_document_versions_content_sha256_hex64"),
        ),
        sa.CheckConstraint(
            "file_format IN ('pdf', 'docx', 'txt')",
            name=op.f("ck_rag_document_versions_valid_file_format"),
        ),
        sa.CheckConstraint(
            "page_count IS NULL OR page_count >= 0",
            name=op.f("ck_rag_document_versions_non_negative_page_count"),
        ),
        sa.CheckConstraint(
            "size_bytes > 0",
            name=op.f("ck_rag_document_versions_positive_size_bytes"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'failed')",
            name=op.f("ck_rag_document_versions_valid_status"),
        ),
        sa.CheckConstraint(
            "version_number > 0",
            name=op.f("ck_rag_document_versions_positive_version_number"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["rag_documents.id"],
            name=op.f("fk_rag_document_versions_document_id_rag_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"],
            ["users.id"],
            name=op.f("fk_rag_document_versions_uploaded_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rag_document_versions")),
        sa.UniqueConstraint("document_id", "content_sha256", name="uq_rag_doc_ver_doc_sha256"),
        sa.UniqueConstraint("document_id", "version_number", name="uq_rag_doc_ver_doc_num"),
        sa.UniqueConstraint("storage_key", name=op.f("uq_rag_document_versions_storage_key")),
    )
    op.create_index(
        "ix_rag_document_versions_doc_status",
        "rag_document_versions",
        ["document_id", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_rag_document_versions_doc_status", table_name="rag_document_versions")
    op.drop_table("rag_document_versions")
    op.drop_index("ix_rag_documents_active_category", table_name="rag_documents")
    op.drop_table("rag_documents")
