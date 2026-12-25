"""Makerspace V2 RAG document ingestion, indexing, and grounded Q&A package (Phases 9.1–9.3)."""

from app.rag.chunking import ChunkSourceRef, TextChunk, chunk_document_text
from app.rag.embeddings import (
    EmbeddingServiceError,
    OllamaEmbeddingClient,
    normalize_vectors,
)
from app.rag.extraction import ExtractionError, ExtractionResult, extract_document_text
from app.rag.generation import (
    GenerationServiceError,
    OllamaGenerationClient,
    RawGenerationOutput,
)
from app.rag.indexer import DocumentIndexService, IndexBuildSummary
from app.rag.qa import (
    ABSTENTION_MESSAGE,
    RagAnswerResult,
    RagCitation,
    RagQAService,
    build_evidence_context,
)
from app.rag.service import DocumentIngestionService
from app.rag.storage import DocumentStorageBackend, LocalDocumentStorage, make_storage_key
from app.rag.validation import (
    ValidatedUpload,
    sanitize_original_filename,
    validate_document_upload,
)
from app.rag.vector_store import (
    FaissVectorStore,
    IndexStatus,
    ManifestEntry,
    VectorStoreError,
)

__all__ = [
    "ABSTENTION_MESSAGE",
    "ChunkSourceRef",
    "DocumentIndexService",
    "DocumentIngestionService",
    "DocumentStorageBackend",
    "EmbeddingServiceError",
    "ExtractionError",
    "ExtractionResult",
    "FaissVectorStore",
    "GenerationServiceError",
    "IndexBuildSummary",
    "IndexStatus",
    "LocalDocumentStorage",
    "ManifestEntry",
    "OllamaEmbeddingClient",
    "OllamaGenerationClient",
    "RagAnswerResult",
    "RagCitation",
    "RagQAService",
    "RawGenerationOutput",
    "TextChunk",
    "ValidatedUpload",
    "VectorStoreError",
    "build_evidence_context",
    "chunk_document_text",
    "extract_document_text",
    "make_storage_key",
    "normalize_vectors",
    "sanitize_original_filename",
    "validate_document_upload",
]
