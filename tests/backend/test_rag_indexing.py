"""Unit tests for Phase 9.2 RAG chunking, Ollama embedding client, and FAISS store."""

import hashlib
import json
import math
import uuid
from pathlib import Path
from unittest.mock import patch

import httpx
import numpy as np
import pytest
from app.rag.chunking import chunk_document_text
from app.rag.embeddings import (
    EmbeddingServiceError,
    OllamaEmbeddingClient,
    normalize_vectors,
)
from app.rag.vector_store import FaissVectorStore, ManifestEntry, VectorStoreError


def _unit_vec(seed: int, dim: int = 768) -> list[float]:
    arr = np.zeros(dim, dtype=np.float32)
    arr[seed % dim] = 1.0
    arr[(seed * 7 + 3) % dim] = 0.25
    norm = float(np.linalg.norm(arr))
    return (arr / norm).tolist()


class TestChunking:
    def test_empty_and_whitespace_return_empty_list(self) -> None:
        doc_id = uuid.uuid4()
        ver_id = uuid.uuid4()
        for raw in (None, "", "   \n\n  "):
            assert (
                chunk_document_text(
                    document_id=doc_id,
                    version_id=ver_id,
                    version_number=1,
                    category="safety",
                    source_filename="a.txt",
                    content_sha256="a" * 64,
                    extracted_text=raw,
                )
                == []
            )

    def test_invalid_chunk_params_raise(self) -> None:
        doc_id = uuid.uuid4()
        ver_id = uuid.uuid4()
        with pytest.raises(ValueError, match="chunk_size"):
            chunk_document_text(
                document_id=doc_id,
                version_id=ver_id,
                version_number=1,
                category="general",
                source_filename="a.txt",
                content_sha256="a" * 64,
                extracted_text="hello",
                chunk_size=0,
            )
        with pytest.raises(ValueError, match="chunk_overlap"):
            chunk_document_text(
                document_id=doc_id,
                version_id=ver_id,
                version_number=1,
                category="general",
                source_filename="a.txt",
                content_sha256="a" * 64,
                extracted_text="hello",
                chunk_size=100,
                chunk_overlap=100,
            )

    def test_preserves_page_and_section_metadata_without_mixing(self) -> None:
        doc_id = uuid.uuid4()
        ver_id = uuid.uuid4()
        text = (
            "[Page 1]\n\n"
            "[Section: Startup]\n\n"
            "Turn on the main breaker before homing.\n\n"
            "[Page 2]\n\n"
            "[Section: Safety]\n\n"
            "Always wear ANSI Z87.1 safety glasses near the spindle."
        )
        chunks = chunk_document_text(
            document_id=doc_id,
            version_id=ver_id,
            version_number=2,
            category="safety",
            source_filename="cnc.pdf",
            content_sha256="b" * 64,
            extracted_text=text,
            chunk_size=200,
            chunk_overlap=20,
        )
        assert len(chunks) == 2
        assert chunks[0].source.page_number == 1
        assert chunks[0].source.section_title == "Startup"
        assert chunks[0].source.version_number == 2
        assert chunks[1].source.page_number == 2
        assert chunks[1].source.section_title == "Safety"
        assert "Turn on" not in chunks[1].text

    def test_overlap_and_deterministic_chunk_ids(self) -> None:
        doc_id = uuid.uuid4()
        ver_id_1 = uuid.uuid4()
        ver_id_2 = uuid.uuid4()
        para1 = "Alpha safety instruction step one. " * 2
        para2 = "Bravo calibration checklist step two. " * 2
        text = f"{para1.strip()}\n\n{para2.strip()}"

        c1 = chunk_document_text(
            document_id=doc_id,
            version_id=ver_id_1,
            version_number=1,
            category="general",
            source_filename="manual.txt",
            content_sha256="c" * 64,
            extracted_text=text,
            chunk_size=110,
            chunk_overlap=20,
        )
        c1_repeat = chunk_document_text(
            document_id=doc_id,
            version_id=ver_id_1,
            version_number=1,
            category="general",
            source_filename="manual.txt",
            content_sha256="c" * 64,
            extracted_text=text,
            chunk_size=110,
            chunk_overlap=20,
        )
        c2 = chunk_document_text(
            document_id=doc_id,
            version_id=ver_id_2,
            version_number=2,
            category="general",
            source_filename="manual.txt",
            content_sha256="c" * 64,
            extracted_text=text,
            chunk_size=110,
            chunk_overlap=20,
        )
        assert len(c1) >= 2
        assert [c.chunk_id for c in c1] == [c.chunk_id for c in c1_repeat]
        assert c1[0].chunk_id != c2[0].chunk_id
        # Tail overlap carried into second chunk when same page/section
        assert para1.strip()[-15:] in c1[1].text

    def test_oversized_single_sentence_splits_cleanly(self) -> None:
        long_text = "x" * 250
        chunks = chunk_document_text(
            document_id=uuid.uuid4(),
            version_id=uuid.uuid4(),
            version_number=1,
            category="general",
            source_filename="long.txt",
            content_sha256="d" * 64,
            extracted_text=long_text,
            chunk_size=100,
            chunk_overlap=20,
        )
        assert len(chunks) >= 3
        assert all(len(c.text) <= 100 for c in chunks)


class TestOllamaEmbeddingClient:
    def test_rejects_non_localhost_url(self) -> None:
        with pytest.raises(ValueError, match="localhost"):
            OllamaEmbeddingClient(base_url="http://example.com:11434")
        with pytest.raises(ValueError, match="localhost"):
            OllamaEmbeddingClient(base_url="ftp://127.0.0.1:11434")

    def test_check_model_available_variants(self) -> None:
        def _handler_exact(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"models": [{"name": "nomic-embed-text:latest"}]})

        client = OllamaEmbeddingClient(
            client=httpx.Client(transport=httpx.MockTransport(_handler_exact))
        )
        assert client.check_model_available() is True

        def _handler_missing(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:3b"}]})

        client_missing = OllamaEmbeddingClient(
            client=httpx.Client(transport=httpx.MockTransport(_handler_missing))
        )
        assert client_missing.check_model_available() is False

        def _handler_err(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="down")

        client_err = OllamaEmbeddingClient(
            client=httpx.Client(transport=httpx.MockTransport(_handler_err))
        )
        assert client_err.check_model_available() is False

    def test_embed_texts_batches_and_normalizes(self) -> None:
        calls: list[list[str]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            batch = body["input"]
            calls.append(batch)
            return httpx.Response(
                200,
                json={"embeddings": [[3.0, 4.0] + [0.0] * 766 for _ in batch]},
            )

        client = OllamaEmbeddingClient(
            client=httpx.Client(transport=httpx.MockTransport(_handler))
        )
        vecs = client.embed_texts(["a", "b", "c"], batch_size=2)
        assert len(calls) == 2
        assert vecs.shape == (3, 768)
        assert vecs.dtype == np.float32
        norms = np.linalg.norm(vecs, axis=1)
        assert np.allclose(norms, 1.0, atol=1e-6)

    def test_embed_texts_error_cases(self) -> None:
        def _timeout(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out")

        with pytest.raises(EmbeddingServiceError, match="timed out"):
            OllamaEmbeddingClient(
                client=httpx.Client(transport=httpx.MockTransport(_timeout))
            ).embed_texts(["hi"])

        def _connect(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        with pytest.raises(EmbeddingServiceError, match="unavailable"):
            OllamaEmbeddingClient(
                client=httpx.Client(transport=httpx.MockTransport(_connect))
            ).embed_texts(["hi"])

        def _not_found(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, json={"error": "model not found"})

        with pytest.raises(EmbeddingServiceError, match="not available"):
            OllamaEmbeddingClient(
                client=httpx.Client(transport=httpx.MockTransport(_not_found))
            ).embed_texts(["hi"])

        def _bad_json(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="{not-json")

        with pytest.raises(EmbeddingServiceError, match="invalid JSON"):
            OllamaEmbeddingClient(
                client=httpx.Client(transport=httpx.MockTransport(_bad_json))
            ).embed_texts(["hi"])

        def _wrong_count(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"embeddings": []})

        with pytest.raises(EmbeddingServiceError, match="count"):
            OllamaEmbeddingClient(
                client=httpx.Client(transport=httpx.MockTransport(_wrong_count))
            ).embed_texts(["hi"])

    def test_normalize_vectors_rejects_bad_dim_nonfinite_bool_and_zero(self) -> None:
        with pytest.raises(EmbeddingServiceError, match="dimension"):
            normalize_vectors([[1.0, 2.0]], expected_dim=4)
        with pytest.raises(EmbeddingServiceError, match="non-finite"):
            normalize_vectors([[math.nan, 1.0]], expected_dim=2)
        with pytest.raises(EmbeddingServiceError, match="non-finite"):
            normalize_vectors([[math.inf, 1.0]], expected_dim=2)
        with pytest.raises(EmbeddingServiceError, match="non-finite"):
            normalize_vectors([[True, 1.0]], expected_dim=2)
        with pytest.raises(EmbeddingServiceError, match="zero-norm"):
            normalize_vectors([[0.0, 0.0]], expected_dim=2)


class TestFaissVectorStore:
    def test_save_load_roundtrip_and_similarity_order(self, tmp_path: Path) -> None:
        store = FaissVectorStore(tmp_path / "idx", expected_dim=4)
        assert store.get_status().ready is False

        v0 = np.asarray([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        v1 = np.asarray([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        entries = [
            ManifestEntry(
                chunk_id="c0",
                text_sha256="1" * 64,
                text="laser cutter safety",
                sources=[{"document_id": "d1", "version_number": 1, "category": "safety"}],
            ),
            ManifestEntry(
                chunk_id="c1",
                text_sha256="2" * 64,
                text="3d printer nozzle",
                sources=[{"document_id": "d2", "version_number": 1, "category": "sop"}],
            ),
        ]
        st = store.save_atomic(vectors=np.vstack([v0, v1]), entries=entries, model="nomic")
        assert st.ready is True
        assert st.chunk_count == 2
        assert store.get_status().build_id == st.build_id

        hits = store.search(v1, top_k=2)
        assert hits[0]["chunk_id"] == "c1"
        assert hits[0]["score"] > hits[1]["score"]

        # Filtering by allowed_doc_versions and category
        filtered = store.search(v0, top_k=2, allowed_doc_versions={"d2": 1}, category="sop")
        assert [h["chunk_id"] for h in filtered] == ["c1"]
        assert store.search(v0, top_k=2, allowed_doc_versions={"d1": 2}) == []

    def test_detects_checksum_tamper_and_cleans_up_temp_files(self, tmp_path: Path) -> None:
        store = FaissVectorStore(tmp_path / "idx", expected_dim=4)
        vec = np.asarray([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32)
        entry = ManifestEntry(
            chunk_id="c0",
            text_sha256=hashlib.sha256(b"hello").hexdigest(),
            text="hello",
            sources=[{"document_id": "d1", "version_number": 1, "category": "general"}],
        )
        store.save_atomic(vectors=vec, entries=[entry], model="nomic")

        # Tamper manifest text without updating checksum
        manifest = json.loads(store.manifest_path.read_text(encoding="utf-8"))
        manifest["entries"][0]["text"] = "TAMPERED"
        store.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        st = store.get_status()
        assert st.ready is False
        assert "checksum" in (st.error or "").lower()
        with pytest.raises(VectorStoreError, match="checksum"):
            store.search(vec[0], top_k=1)

        # Simulate interrupted os.replace during rebuild
        store2 = FaissVectorStore(tmp_path / "idx2", expected_dim=4)
        with (
            patch("app.rag.vector_store.os.replace", side_effect=OSError("disk full")),
            pytest.raises(OSError, match="disk full"),
        ):
            store2.save_atomic(vectors=vec, entries=[entry], model="nomic")
        assert list((tmp_path / "idx2").glob("*.tmp")) == []
        assert store2.get_status().ready is False

    def test_rejects_mismatched_vector_count_and_dim(self, tmp_path: Path) -> None:
        store = FaissVectorStore(tmp_path / "idx", expected_dim=4)
        entry = ManifestEntry(
            chunk_id="c0",
            text_sha256="0" * 64,
            text="hello",
            sources=[],
        )
        with pytest.raises(VectorStoreError, match="shape"):
            store.save_atomic(
                vectors=np.ones((1, 2), dtype=np.float32), entries=[entry], model="nomic"
            )
        with pytest.raises(VectorStoreError, match="count"):
            store.save_atomic(
                vectors=np.ones((2, 4), dtype=np.float32), entries=[entry], model="nomic"
            )
