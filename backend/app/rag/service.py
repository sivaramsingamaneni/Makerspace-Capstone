"""Transactional RAG document ingestion, versioning, and cleanup service (Phase 9.1)."""

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.documents import (
    DOCUMENT_CATEGORIES,
    RagDocument,
    RagDocumentVersion,
)
from app.rag.extraction import ExtractionError, extract_document_text
from app.rag.storage import DocumentStorageBackend, make_storage_key
from app.rag.validation import validate_document_upload
from app.services.audit import record_audit_log
from app.services.errors import ConflictError, NotFoundError, ValidationError
from app.services.guards import require_active_user

logger = logging.getLogger(__name__)


class DocumentIngestionService:
    """Manages approved Makerspace document ingestion, versioning, and soft deletion.

    Never commits independently and never leaks storage paths or raw extraction traces.
    """

    @staticmethod
    def _validate_category(category: str) -> str:
        clean = category.strip().lower()
        if clean not in DOCUMENT_CATEGORIES:
            raise ValidationError(
                f"Invalid document category '{category}'. "
                f"Allowed: {', '.join(DOCUMENT_CATEGORIES)}."
            )
        return clean

    @staticmethod
    def _process_version_extraction(
        version: RagDocumentVersion,
        data: bytes,
    ) -> None:
        version.status = "processing"
        try:
            result = extract_document_text(version.file_format, data)
            version.extracted_text = result.text
            version.page_count = result.page_count
            version.status = "completed"
            version.extraction_error_code = None
        except ExtractionError as exc:
            version.status = "failed"
            version.extracted_text = None
            version.extraction_error_code = exc.code
        version.processed_at = datetime.now(UTC)

    @staticmethod
    def upload_new_document(
        db: Session,
        *,
        storage: DocumentStorageBackend,
        actor_id: uuid.UUID,
        title: str,
        category: str,
        raw_filename: str | None,
        data: bytes,
        max_upload_bytes: int,
    ) -> tuple[RagDocument, RagDocumentVersion]:
        """Validate, store, register, and extract text for a new document (version 1)."""
        require_active_user(db, actor_id, "Uploader")
        clean_title = title.strip()
        if not clean_title:
            raise ValidationError("Document title must be non-empty.")
        if len(clean_title) > 200:
            raise ValidationError("Document title must be at most 200 characters.")
        clean_category = DocumentIngestionService._validate_category(category)

        validated = validate_document_upload(
            raw_filename=raw_filename,
            data=data,
            max_upload_bytes=max_upload_bytes,
        )

        doc_id = uuid.uuid4()
        ver_id = uuid.uuid4()
        storage_key = make_storage_key(doc_id, ver_id, validated.file_format)

        storage.save_bytes(storage_key, data)
        try:
            doc = RagDocument(
                id=doc_id,
                title=clean_title,
                category=clean_category,
                access_scope="institution",
                is_active=True,
                current_version=1,
                created_by=actor_id,
            )
            db.add(doc)
            db.flush()

            version = RagDocumentVersion(
                id=ver_id,
                document_id=doc.id,
                version_number=1,
                original_filename=validated.original_filename,
                file_format=validated.file_format,
                storage_key=storage_key,
                content_sha256=validated.content_sha256,
                size_bytes=validated.size_bytes,
                status="pending",
                uploaded_by=actor_id,
            )
            db.add(version)
            db.flush()

            DocumentIngestionService._process_version_extraction(version, data)
            db.flush()

            record_audit_log(
                db,
                actor_id=actor_id,
                action="rag_document.uploaded",
                entity_type="rag_document",
                entity_id=doc.id,
                after_data={
                    "title": doc.title,
                    "category": doc.category,
                    "version_number": 1,
                    "file_format": version.file_format,
                    "size_bytes": version.size_bytes,
                    "status": version.status,
                },
            )
            return doc, version
        except Exception:
            storage.delete_key(storage_key)
            raise

    @staticmethod
    def upload_new_version(
        db: Session,
        *,
        storage: DocumentStorageBackend,
        document_id: uuid.UUID,
        actor_id: uuid.UUID,
        raw_filename: str | None,
        data: bytes,
        max_upload_bytes: int,
    ) -> tuple[RagDocument, RagDocumentVersion]:
        """Append a new immutable version without overwriting any previous version."""
        require_active_user(db, actor_id, "Uploader")
        doc = db.execute(
            select(RagDocument).where(RagDocument.id == document_id).with_for_update()
        ).scalar_one_or_none()
        if doc is None:
            raise NotFoundError(f"Document '{document_id}' not found.")
        if not doc.is_active:
            raise ConflictError("Cannot upload a new version to a deleted document.")

        validated = validate_document_upload(
            raw_filename=raw_filename,
            data=data,
            max_upload_bytes=max_upload_bytes,
        )

        dup = db.execute(
            select(RagDocumentVersion.id).where(
                RagDocumentVersion.document_id == doc.id,
                RagDocumentVersion.content_sha256 == validated.content_sha256,
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise ConflictError("An identical file version already exists for this document.")

        next_version = doc.current_version + 1
        ver_id = uuid.uuid4()
        storage_key = make_storage_key(doc.id, ver_id, validated.file_format)

        storage.save_bytes(storage_key, data)
        try:
            version = RagDocumentVersion(
                id=ver_id,
                document_id=doc.id,
                version_number=next_version,
                original_filename=validated.original_filename,
                file_format=validated.file_format,
                storage_key=storage_key,
                content_sha256=validated.content_sha256,
                size_bytes=validated.size_bytes,
                status="pending",
                uploaded_by=actor_id,
            )
            doc.current_version = next_version
            db.add(version)
            db.flush()

            DocumentIngestionService._process_version_extraction(version, data)
            db.flush()

            record_audit_log(
                db,
                actor_id=actor_id,
                action="rag_document.version_uploaded",
                entity_type="rag_document",
                entity_id=doc.id,
                after_data={
                    "version_number": next_version,
                    "file_format": version.file_format,
                    "size_bytes": version.size_bytes,
                    "status": version.status,
                },
            )
            return doc, version
        except Exception:
            storage.delete_key(storage_key)
            raise

    @staticmethod
    def list_documents(
        db: Session,
        *,
        limit: int = 20,
        offset: int = 0,
        category: str | None = None,
        include_deleted: bool = False,
    ) -> tuple[list[RagDocument], int]:
        stmt = select(RagDocument)
        count_stmt = select(func.count(RagDocument.id)).select_from(RagDocument)
        if not include_deleted:
            stmt = stmt.where(RagDocument.is_active.is_(True))
            count_stmt = count_stmt.where(RagDocument.is_active.is_(True))
        if category is not None and category.strip():
            c = category.strip().lower()
            stmt = stmt.where(RagDocument.category == c)
            count_stmt = count_stmt.where(RagDocument.category == c)

        total = int(db.execute(count_stmt).scalar_one())
        rows = (
            db.execute(
                stmt.order_by(RagDocument.created_at.desc(), RagDocument.id.asc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        return list(rows), total

    @staticmethod
    def cleanup_storage_keys(
        storage: DocumentStorageBackend,
        storage_keys: list[str],
        *,
        document_id: uuid.UUID,
    ) -> int:
        """Delete stored binary files after DB commit; never exposes paths or re-raises."""
        removed_files = 0
        failed_count = 0
        for key in storage_keys:
            try:
                if storage.delete_key(key):
                    removed_files += 1
            except Exception:
                failed_count += 1
        if failed_count > 0:
            logger.error(
                "RAG storage cleanup incomplete after soft-delete: document_id=%s failed=%d",
                document_id,
                failed_count,
            )
        return removed_files

    @staticmethod
    def soft_delete_document(
        db: Session,
        *,
        document_id: uuid.UUID,
        actor_id: uuid.UUID,
    ) -> tuple[RagDocument, list[str]]:
        """Soft-delete a document in DB and return storage keys to remove post-commit (M1)."""
        require_active_user(db, actor_id, "Actor")
        doc = db.execute(
            select(RagDocument).where(RagDocument.id == document_id).with_for_update()
        ).scalar_one_or_none()
        if doc is None:
            raise NotFoundError(f"Document '{document_id}' not found.")
        if not doc.is_active:
            raise ConflictError("Document is already deleted.")

        storage_keys = list(
            db.execute(
                select(RagDocumentVersion.storage_key).where(
                    RagDocumentVersion.document_id == doc.id
                )
            )
            .scalars()
            .all()
        )
        doc.is_active = False
        doc.deleted_by = actor_id
        doc.deleted_at = datetime.now(UTC)
        db.flush()

        record_audit_log(
            db,
            actor_id=actor_id,
            action="rag_document.deleted",
            entity_type="rag_document",
            entity_id=doc.id,
            before_data={"is_active": True},
            after_data={"is_active": False, "scheduled_file_removals": len(storage_keys)},
        )
        return doc, storage_keys

    @staticmethod
    def delete_document(
        db: Session,
        *,
        storage: DocumentStorageBackend,
        document_id: uuid.UUID,
        actor_id: uuid.UUID,
    ) -> tuple[RagDocument, int]:
        """Soft-delete a document and remove stored files (prefer post-commit helper in API)."""
        doc, storage_keys = DocumentIngestionService.soft_delete_document(
            db,
            document_id=document_id,
            actor_id=actor_id,
        )
        removed_files = DocumentIngestionService.cleanup_storage_keys(
            storage,
            storage_keys,
            document_id=doc.id,
        )
        return doc, removed_files
