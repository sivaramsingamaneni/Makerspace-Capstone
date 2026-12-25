"""High-level RAG indexing and authorized retrieval service (Phase 9.2)."""

from dataclasses import asdict, dataclass

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.documents import RagDocument, RagDocumentVersion
from app.rag.chunking import chunk_document_text
from app.rag.embeddings import EmbeddingServiceError, OllamaEmbeddingClient
from app.rag.vector_store import FaissVectorStore, IndexStatus, ManifestEntry


@dataclass(frozen=True)
class IndexBuildSummary:
    status: IndexStatus
    active_document_count: int
    raw_chunk_count: int
    indexed_chunk_count: int
    deduplicated_chunks: int
    skipped_documents: int


class DocumentIndexService:
    """Rebuilds the FAISS index from PostgreSQL and performs authorization-filtered retrieval.

    Strictly decoupled from transactional inventory, request, and booking workflows.
    """

    @staticmethod
    def _load_active_current_versions(
        db: Session,
    ) -> list[tuple[RagDocument, RagDocumentVersion]]:
        rows = db.execute(
            select(RagDocument, RagDocumentVersion)
            .join(
                RagDocumentVersion,
                (RagDocumentVersion.document_id == RagDocument.id)
                & (RagDocumentVersion.version_number == RagDocument.current_version),
            )
            .where(RagDocument.is_active.is_(True))
            .order_by(RagDocument.id.asc())
        ).all()
        return [(doc, ver) for doc, ver in rows]

    @staticmethod
    def rebuild_index(
        db: Session,
        *,
        embedder: OllamaEmbeddingClient,
        store: FaissVectorStore,
        chunk_size: int = 800,
        chunk_overlap: int = 120,
        batch_size: int = 16,
    ) -> IndexBuildSummary:
        """Rebuild FAISS index atomically from all active current completed document versions."""
        if not embedder.check_model_available():
            raise EmbeddingServiceError(
                f"Embedding model '{embedder.model}' is not available on local Ollama."
            )

        active_rows = DocumentIndexService._load_active_current_versions(db)
        entries_by_text_hash: dict[str, ManifestEntry] = {}
        raw_chunk_count = 0
        skipped_docs = 0

        for doc, ver in active_rows:
            if ver.status != "completed" or not ver.extracted_text:
                skipped_docs += 1
                continue
            doc_chunks = chunk_document_text(
                document_id=doc.id,
                version_id=ver.id,
                version_number=ver.version_number,
                category=doc.category,
                source_filename=ver.original_filename,
                content_sha256=ver.content_sha256,
                extracted_text=ver.extracted_text,
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
            )
            if not doc_chunks:
                skipped_docs += 1
                continue

            raw_chunk_count += len(doc_chunks)
            for chunk in doc_chunks:
                src_dict = asdict(chunk.source)
                existing = entries_by_text_hash.get(chunk.text_sha256)
                if existing is not None:
                    # Deduplicate identical text while preserving ALL source document references
                    if src_dict not in existing.sources:
                        existing.sources.append(src_dict)
                else:
                    entries_by_text_hash[chunk.text_sha256] = ManifestEntry(
                        chunk_id=chunk.chunk_id,
                        text_sha256=chunk.text_sha256,
                        text=chunk.text,
                        sources=[src_dict],
                    )

        dedup_entries = list(entries_by_text_hash.values())
        if dedup_entries:
            texts = [e.text for e in dedup_entries]
            vectors = embedder.embed_texts(texts, batch_size=batch_size)
        else:
            vectors = np.empty((0, embedder.expected_dim), dtype=np.float32)

        status = store.save_atomic(
            vectors=vectors,
            entries=dedup_entries,
            model=embedder.model,
        )
        return IndexBuildSummary(
            status=status,
            active_document_count=len(active_rows),
            raw_chunk_count=raw_chunk_count,
            indexed_chunk_count=len(dedup_entries),
            deduplicated_chunks=raw_chunk_count - len(dedup_entries),
            skipped_documents=skipped_docs,
        )

    @staticmethod
    def retrieve(
        db: Session,
        *,
        query: str,
        embedder: OllamaEmbeddingClient,
        store: FaissVectorStore,
        top_k: int = 5,
        category: str | None = None,
    ) -> list[dict]:
        """Embed query and return only active current-version document chunks."""
        clean_query = query.strip()
        if not clean_query:
            return []

        active_rows = DocumentIndexService._load_active_current_versions(db)
        allowed_doc_versions = {
            str(doc.id): ver.version_number
            for doc, ver in active_rows
            if ver.status == "completed"
        }
        if not allowed_doc_versions:
            return []

        query_vec = embedder.embed_texts([clean_query], batch_size=1)[0]
        return store.search(
            query_vec,
            top_k=top_k,
            allowed_doc_versions=allowed_doc_versions,
            category=category.strip().lower() if category and category.strip() else None,
        )
