"""Pydantic schemas for RAG document ingestion APIs (Phase 9.1).

Never expose ``storage_key``, absolute filesystem paths, or internal stack traces.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class DocumentVersionSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    version_number: int
    original_filename: str
    file_format: str
    size_bytes: int
    status: str
    page_count: int | None = None
    extraction_error_code: str | None = None
    uploaded_by: uuid.UUID
    processed_at: datetime | None = None
    created_at: datetime


class DocumentVersionDetailResponse(DocumentVersionSummaryResponse):
    extracted_text: str | None = None


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    category: str
    access_scope: str
    is_active: bool
    current_version: int
    created_by: uuid.UUID
    deleted_by: uuid.UUID | None = None
    deleted_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DocumentDetailResponse(DocumentResponse):
    versions: list[DocumentVersionSummaryResponse] = Field(default_factory=list)


class DocumentUploadResponse(BaseModel):
    document: DocumentResponse
    version: DocumentVersionSummaryResponse


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]
    total: int
    limit: int
    offset: int


class DocumentDeleteResponse(BaseModel):
    document: DocumentResponse
    removed_files: int


class IndexStatusResponse(BaseModel):
    ready: bool
    build_id: str | None = None
    model: str | None = None
    dimension: int | None = None
    chunk_count: int = 0
    built_at: str | None = None
    error: str | None = None


class IndexRebuildResponse(BaseModel):
    status: IndexStatusResponse
    active_document_count: int
    raw_chunk_count: int
    indexed_chunk_count: int
    deduplicated_chunks: int
    skipped_documents: int


class DocumentSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    category: str | None = Field(default=None, max_length=50)


class DocumentChunkSourceResponse(BaseModel):
    document_id: str
    version_id: str
    version_number: int
    category: str
    source_filename: str
    content_sha256: str
    page_number: int | None = None
    section_title: str | None = None


class DocumentSearchResultResponse(BaseModel):
    chunk_id: str
    score: float
    text: str
    sources: list[DocumentChunkSourceResponse]


class DocumentSearchResponse(BaseModel):
    query: str
    total: int
    results: list[DocumentSearchResultResponse]


class DocumentAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    top_k: int | None = Field(default=None, ge=1, le=10)
    category: str | None = Field(default=None, max_length=50)


class DocumentCitationResponse(BaseModel):
    source_ref_id: str
    document_id: str
    title: str
    version_number: int
    source_filename: str
    page_number: int | None = None
    section_title: str | None = None


class DocumentAskResponse(BaseModel):
    question: str
    answer: str
    abstained: bool
    citations: list[DocumentCitationResponse]
    model: str
    retrieved_chunk_count: int
    used_source_count: int
