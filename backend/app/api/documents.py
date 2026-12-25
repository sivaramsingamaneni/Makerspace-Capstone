"""Secure RAG document ingestion, versioning, listing, and deletion endpoints (Phase 9.1)."""

import logging
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Path, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_csrf, require_permission
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.permissions import PERM_DOCUMENTS_MANAGE, PERM_DOCUMENTS_READ
from app.models.documents import RagDocument, RagDocumentVersion
from app.models.identity import User
from app.rag.embeddings import EmbeddingServiceError, OllamaEmbeddingClient
from app.rag.generation import GenerationServiceError, OllamaGenerationClient
from app.rag.indexer import DocumentIndexService
from app.rag.qa import RagQAService
from app.rag.service import DocumentIngestionService
from app.rag.storage import DocumentStorageBackend, LocalDocumentStorage
from app.rag.vector_store import FaissVectorStore, VectorStoreError
from app.schemas.documents import (
    DocumentAskRequest,
    DocumentAskResponse,
    DocumentCitationResponse,
    DocumentDeleteResponse,
    DocumentDetailResponse,
    DocumentListResponse,
    DocumentResponse,
    DocumentSearchRequest,
    DocumentSearchResponse,
    DocumentSearchResultResponse,
    DocumentUploadResponse,
    DocumentVersionDetailResponse,
    DocumentVersionSummaryResponse,
    IndexRebuildResponse,
    IndexStatusResponse,
)
from app.services.auth import AuthService
from app.services.errors import ConflictError, NotFoundError, ValidationError

router = APIRouter(prefix="/documents", tags=["documents"])
logger = logging.getLogger(__name__)


def get_document_storage(
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> DocumentStorageBackend:
    """Return configured pluggable storage backend (local git-ignored directory in MVP)."""
    return LocalDocumentStorage(settings.rag_storage_dir)


def get_embedding_client(
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> OllamaEmbeddingClient:
    """Return local Ollama embedding client (never auto-downloads models)."""
    return OllamaEmbeddingClient(
        base_url=settings.ollama_base_url,
        model=settings.ollama_embed_model,
        expected_dim=settings.ollama_embed_dim,
        timeout_seconds=settings.ollama_timeout_seconds,
    )


def get_vector_store(
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> FaissVectorStore:
    """Return local FAISS vector store backed by a git-ignored directory."""
    return FaissVectorStore(
        settings.rag_index_dir,
        expected_dim=settings.ollama_embed_dim,
    )


def get_generation_client(
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> OllamaGenerationClient:
    """Return local Ollama generation client (separate cold-start timeout)."""
    return OllamaGenerationClient(
        base_url=settings.ollama_base_url,
        model=settings.ollama_gen_model,
        timeout_seconds=settings.ollama_gen_timeout_seconds,
    )


def _has_manage_permission(db: Session, user_id: uuid.UUID) -> bool:
    _roles, perms = AuthService.get_user_roles_and_permissions(db, user_id=user_id)
    return PERM_DOCUMENTS_MANAGE in perms


def _map_err(db: Session, exc: Exception) -> HTTPException:
    db.rollback()
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        )
    raise exc


def _cleanup_after_commit_failure(
    storage: DocumentStorageBackend,
    storage_key: str,
    document_id: uuid.UUID,
) -> None:
    """Best-effort remove newly written file after a DB commit failure without leaking paths."""
    try:
        storage.delete_key(storage_key)
    except Exception:
        logger.error(
            "RAG storage cleanup failed after DB commit error: document_id=%s",
            document_id,
        )


async def _read_bounded_upload(upload: UploadFile, max_bytes: int) -> bytes:
    """Read at most ``max_bytes + 1`` bytes to reject oversized uploads early."""
    chunk = await upload.read(max_bytes + 1)
    if len(chunk) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Uploaded file exceeds maximum allowed size of {max_bytes} bytes.",
        )
    return chunk


@router.post(
    "",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and ingest a new approved Makerspace document (version 1)",
)
async def upload_document(
    title: str = Form(..., min_length=1, max_length=200),
    category: str = Form(default="general", max_length=50),
    file: UploadFile = File(...),  # noqa: B008
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_DOCUMENTS_MANAGE)),  # noqa: B008
    storage: DocumentStorageBackend = Depends(get_document_storage),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DocumentUploadResponse:
    data = await _read_bounded_upload(file, settings.rag_max_upload_bytes)
    try:
        doc, version = DocumentIngestionService.upload_new_document(
            db,
            storage=storage,
            actor_id=admin.id,
            title=title,
            category=category,
            raw_filename=file.filename,
            data=data,
            max_upload_bytes=settings.rag_max_upload_bytes,
        )
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc

    saved_key = version.storage_key
    saved_doc_id = doc.id
    try:
        db.commit()
    except Exception:
        db.rollback()
        _cleanup_after_commit_failure(storage, saved_key, saved_doc_id)
        raise

    db.refresh(doc)
    db.refresh(version)
    return DocumentUploadResponse(
        document=DocumentResponse.model_validate(doc),
        version=DocumentVersionSummaryResponse.model_validate(version),
    )


@router.post(
    "/{document_id}/versions",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a new version for an existing document (preserves prior versions)",
)
async def upload_document_version(
    document_id: uuid.UUID,
    file: UploadFile = File(...),  # noqa: B008
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_DOCUMENTS_MANAGE)),  # noqa: B008
    storage: DocumentStorageBackend = Depends(get_document_storage),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DocumentUploadResponse:
    data = await _read_bounded_upload(file, settings.rag_max_upload_bytes)
    try:
        doc, version = DocumentIngestionService.upload_new_version(
            db,
            storage=storage,
            document_id=document_id,
            actor_id=admin.id,
            raw_filename=file.filename,
            data=data,
            max_upload_bytes=settings.rag_max_upload_bytes,
        )
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc

    saved_key = version.storage_key
    saved_doc_id = doc.id
    try:
        db.commit()
    except Exception:
        db.rollback()
        _cleanup_after_commit_failure(storage, saved_key, saved_doc_id)
        raise

    db.refresh(doc)
    db.refresh(version)
    return DocumentUploadResponse(
        document=DocumentResponse.model_validate(doc),
        version=DocumentVersionSummaryResponse.model_validate(version),
    )


@router.get(
    "",
    response_model=DocumentListResponse,
    status_code=status.HTTP_200_OK,
    summary="List ingested Makerspace documents with pagination and filters",
)
def list_documents(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    category: str | None = Query(default=None, max_length=50),
    include_deleted: bool = Query(default=False),
    user: User = Depends(require_permission(PERM_DOCUMENTS_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DocumentListResponse:
    if include_deleted and not _has_manage_permission(db, user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Viewing deleted documents requires documents.manage permission.",
        )
    rows, total = DocumentIngestionService.list_documents(
        db,
        limit=limit,
        offset=offset,
        category=category,
        include_deleted=include_deleted,
    )
    db.commit()
    return DocumentListResponse(
        items=[DocumentResponse.model_validate(d) for d in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/index/status",
    response_model=IndexStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="Check local FAISS vector index readiness and metadata",
)
def get_index_status(
    _user: User = Depends(require_permission(PERM_DOCUMENTS_READ)),  # noqa: B008
    store: FaissVectorStore = Depends(get_vector_store),  # noqa: B008
) -> IndexStatusResponse:
    st = store.get_status()
    return IndexStatusResponse(
        ready=st.ready,
        build_id=st.build_id,
        model=st.model,
        dimension=st.dimension,
        chunk_count=st.chunk_count,
        built_at=st.built_at,
        error=st.error,
    )


@router.post(
    "/index/rebuild",
    response_model=IndexRebuildResponse,
    status_code=status.HTTP_200_OK,
    summary="Rebuild the FAISS vector index atomically from active document versions",
)
def rebuild_index(
    _csrf: None = Depends(require_csrf),  # noqa: B008
    _admin: User = Depends(require_permission(PERM_DOCUMENTS_MANAGE)),  # noqa: B008
    embedder: OllamaEmbeddingClient = Depends(get_embedding_client),  # noqa: B008
    store: FaissVectorStore = Depends(get_vector_store),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> IndexRebuildResponse:
    try:
        summary = DocumentIndexService.rebuild_index(
            db,
            embedder=embedder,
            store=store,
            chunk_size=settings.rag_chunk_size,
            chunk_overlap=settings.rag_chunk_overlap,
            batch_size=settings.rag_embed_batch_size,
        )
    except (EmbeddingServiceError, VectorStoreError) as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    db.commit()
    return IndexRebuildResponse(
        status=IndexStatusResponse(
            ready=summary.status.ready,
            build_id=summary.status.build_id,
            model=summary.status.model,
            dimension=summary.status.dimension,
            chunk_count=summary.status.chunk_count,
            built_at=summary.status.built_at,
            error=summary.status.error,
        ),
        active_document_count=summary.active_document_count,
        raw_chunk_count=summary.raw_chunk_count,
        indexed_chunk_count=summary.indexed_chunk_count,
        deduplicated_chunks=summary.deduplicated_chunks,
        skipped_documents=summary.skipped_documents,
    )


@router.post(
    "/search",
    response_model=DocumentSearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Semantic search across active current-version Makerspace documents",
)
def search_documents(
    payload: DocumentSearchRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    _user: User = Depends(require_permission(PERM_DOCUMENTS_READ)),  # noqa: B008
    embedder: OllamaEmbeddingClient = Depends(get_embedding_client),  # noqa: B008
    store: FaissVectorStore = Depends(get_vector_store),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DocumentSearchResponse:
    try:
        results = DocumentIndexService.retrieve(
            db,
            query=payload.query,
            embedder=embedder,
            store=store,
            top_k=payload.top_k,
            category=payload.category,
        )
    except (EmbeddingServiceError, VectorStoreError) as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    db.commit()
    return DocumentSearchResponse(
        query=payload.query.strip(),
        total=len(results),
        results=[DocumentSearchResultResponse.model_validate(r) for r in results],
    )


@router.post(
    "/ask",
    response_model=DocumentAskResponse,
    status_code=status.HTTP_200_OK,
    summary="Answer a documentation question strictly from retrieved Makerspace documents",
)
def ask_documents(
    payload: DocumentAskRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    _user: User = Depends(require_permission(PERM_DOCUMENTS_READ)),  # noqa: B008
    embedder: OllamaEmbeddingClient = Depends(get_embedding_client),  # noqa: B008
    store: FaissVectorStore = Depends(get_vector_store),  # noqa: B008
    generator: OllamaGenerationClient = Depends(get_generation_client),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DocumentAskResponse:
    effective_top_k = (
        payload.top_k if payload.top_k is not None else settings.rag_qa_top_k
    )
    try:
        result = RagQAService.answer_question(
            db,
            question=payload.question,
            embedder=embedder,
            store=store,
            generator=generator,
            top_k=effective_top_k,
            max_context_chars=settings.rag_qa_max_context_chars,
            min_score=settings.rag_qa_min_score,
            category=payload.category,
        )
    except (EmbeddingServiceError, VectorStoreError, GenerationServiceError) as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    db.commit()
    return DocumentAskResponse(
        question=result.question,
        answer=result.answer,
        abstained=result.abstained,
        citations=[
            DocumentCitationResponse(
                source_ref_id=c.source_ref_id,
                document_id=c.document_id,
                title=c.title,
                version_number=c.version_number,
                source_filename=c.source_filename,
                page_number=c.page_number,
                section_title=c.section_title,
            )
            for c in result.citations
        ],
        model=result.model,
        retrieved_chunk_count=result.retrieved_chunk_count,
        used_source_count=result.used_source_count,
    )


@router.get(
    "/{document_id}",
    response_model=DocumentDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="View document metadata and version history (no storage paths exposed)",
)
def get_document(
    document_id: uuid.UUID,
    include_deleted: bool = Query(default=False),
    user: User = Depends(require_permission(PERM_DOCUMENTS_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DocumentDetailResponse:
    if include_deleted and not _has_manage_permission(db, user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Viewing deleted documents requires documents.manage permission.",
        )
    stmt = select(RagDocument).where(RagDocument.id == document_id)
    if not include_deleted:
        stmt = stmt.where(RagDocument.is_active.is_(True))
    doc = db.execute(stmt).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    versions = (
        db.execute(
            select(RagDocumentVersion)
            .where(RagDocumentVersion.document_id == doc.id)
            .order_by(RagDocumentVersion.version_number.desc())
        )
        .scalars()
        .all()
    )
    db.commit()
    return DocumentDetailResponse(
        **DocumentResponse.model_validate(doc).model_dump(),
        versions=[DocumentVersionSummaryResponse.model_validate(v) for v in versions],
    )


@router.get(
    "/{document_id}/versions/{version_number}",
    response_model=DocumentVersionDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve metadata and extracted text for an active document version",
)
def get_document_version(
    document_id: uuid.UUID,
    version_number: int = Path(..., ge=1),
    _user: User = Depends(require_permission(PERM_DOCUMENTS_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DocumentVersionDetailResponse:
    version = db.execute(
        select(RagDocumentVersion)
        .join(RagDocument, RagDocument.id == RagDocumentVersion.document_id)
        .where(
            RagDocumentVersion.document_id == document_id,
            RagDocumentVersion.version_number == version_number,
            RagDocument.is_active.is_(True),
        )
    ).scalar_one_or_none()
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document version not found."
        )
    db.commit()
    return DocumentVersionDetailResponse.model_validate(version)


@router.delete(
    "/{document_id}",
    response_model=DocumentDeleteResponse,
    status_code=status.HTTP_200_OK,
    summary="Soft-delete a document and remove stored binary files after commit",
)
def delete_document(
    document_id: uuid.UUID,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_DOCUMENTS_MANAGE)),  # noqa: B008
    storage: DocumentStorageBackend = Depends(get_document_storage),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DocumentDeleteResponse:
    try:
        doc, storage_keys = DocumentIngestionService.soft_delete_document(
            db,
            document_id=document_id,
            actor_id=admin.id,
        )
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc

    # M1: Commit soft-delete in DB FIRST, then remove binary files post-commit
    db.commit()
    removed_files = DocumentIngestionService.cleanup_storage_keys(
        storage,
        storage_keys,
        document_id=doc.id,
    )
    db.refresh(doc)
    return DocumentDeleteResponse(
        document=DocumentResponse.model_validate(doc),
        removed_files=removed_files,
    )
