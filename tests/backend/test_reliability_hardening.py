"""Unit tests for Phase 9.8 M1 (atomic FAISS pointer) and M3 (Ollama concurrency guard)."""

import json
import threading
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import numpy as np
import pytest
from app.core.ollama_guard import (
    OllamaBusyError,
    OllamaConcurrencyGuard,
    get_ollama_guard,
)
from app.rag.embeddings import EmbeddingServiceError, OllamaEmbeddingClient
from app.rag.generation import GenerationServiceError, OllamaGenerationClient
from app.rag.vector_store import (
    POINTER_FILENAME,
    FaissVectorStore,
    ManifestEntry,
    VectorStoreError,
)
from app.services.assistant import AssistantRouterError, OllamaAssistantRouter
from app.services.intelligence_qa import OllamaOperationalRouter, OperationalLLMError


def _entry(chunk_id: str, text_val: str) -> ManifestEntry:
    return ManifestEntry(
        chunk_id=chunk_id,
        text_sha256="a" * 64,
        text=text_val,
        sources=[{"document_id": "d1", "version_number": 1, "category": "safety"}],
    )


class TestFaissAtomicPointerM1:
    def test_publishes_immutable_pair_and_cleans_up_previous_build(self, tmp_path: Path) -> None:
        idx_dir = tmp_path / "faiss"
        store = FaissVectorStore(idx_dir, expected_dim=4)
        v1 = np.asarray([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32)
        v2 = np.asarray([[0.0, 1.0, 0.0, 0.0]], dtype=np.float32)

        # Seed an abandoned .tmp file
        idx_dir.mkdir(parents=True, exist_ok=True)
        abandoned = idx_dir / ".stale.tmp"
        abandoned.write_text("junk", encoding="utf-8")

        st1 = store.save_atomic(vectors=v1, entries=[_entry("c1", "first build")], model="nomic")
        assert (idx_dir / POINTER_FILENAME).exists()
        assert (idx_dir / f"index.{st1.build_id}.faiss").exists()
        assert (idx_dir / f"manifest.{st1.build_id}.json").exists()
        assert not abandoned.exists()

        st2 = store.save_atomic(vectors=v2, entries=[_entry("c2", "second build")], model="nomic")
        assert st2.build_id != st1.build_id
        assert (idx_dir / f"index.{st2.build_id}.faiss").exists()
        assert not (idx_dir / f"index.{st1.build_id}.faiss").exists()
        assert store.get_status().build_id == st2.build_id

    def test_interrupted_rebuild_preserves_previous_valid_index(self, tmp_path: Path) -> None:
        idx_dir = tmp_path / "faiss"
        store = FaissVectorStore(idx_dir, expected_dim=4)
        v1 = np.asarray([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32)
        v2 = np.asarray([[0.0, 1.0, 0.0, 0.0]], dtype=np.float32)

        st1 = store.save_atomic(vectors=v1, entries=[_entry("c1", "good v1")], model="nomic")
        real_replace = __import__("os").replace

        def _fail_on_pointer(src: str | Path, dst: str | Path) -> None:
            if str(dst).endswith(POINTER_FILENAME):
                raise OSError("simulated pointer failure")
            real_replace(src, dst)

        with (
            patch("app.rag.vector_store.os.replace", side_effect=_fail_on_pointer),
            pytest.raises(OSError, match="simulated pointer failure"),
        ):
            store.save_atomic(vectors=v2, entries=[_entry("c2", "failed v2")], model="nomic")

        # Previous build remains completely intact and searchable; zero temp files left
        assert store.get_status().build_id == st1.build_id
        hits = store.search(v1[0], top_k=1)
        assert hits[0]["text"] == "good v1"
        assert list(idx_dir.glob("*.tmp")) == []

    def test_corrupted_mismatched_and_traversal_pointers_fail_closed(self, tmp_path: Path) -> None:
        idx_dir = tmp_path / "faiss"
        store = FaissVectorStore(idx_dir, expected_dim=4)
        v1 = np.asarray([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32)
        store.save_atomic(vectors=v1, entries=[_entry("c1", "ok")], model="nomic")
        ptr_path = idx_dir / POINTER_FILENAME
        valid_ptr = json.loads(ptr_path.read_text(encoding="utf-8"))

        # Mismatched build_id
        bad_id = {**valid_ptr, "build_id": "wrong-id"}
        ptr_path.write_text(json.dumps(bad_id), encoding="utf-8")
        with pytest.raises(VectorStoreError, match="build_id"):
            store.search(v1[0], top_k=1)

        # Path traversal attempt
        bad_path = {**valid_ptr, "index_file": "../evil.faiss"}
        ptr_path.write_text(json.dumps(bad_path), encoding="utf-8")
        with pytest.raises(VectorStoreError, match="invalid index filename"):
            store.search(v1[0], top_k=1)

        # Corrupted JSON pointer
        ptr_path.write_text("{not-json", encoding="utf-8")
        assert store.get_status().ready is False

    def test_concurrent_reads_during_rebuild_never_mix_pairs(self, tmp_path: Path) -> None:
        idx_dir = tmp_path / "faiss"
        store = FaissVectorStore(idx_dir, expected_dim=4)
        v1 = np.asarray([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32)
        store.save_atomic(vectors=v1, entries=[_entry("c0", "v0")], model="nomic")

        errors: list[Exception] = []
        stop = threading.Event()

        def _reader() -> None:
            while not stop.is_set():
                try:
                    hits = store.search(v1[0], top_k=1)
                    assert hits[0]["text"].startswith("v")
                except (VectorStoreError, OSError, AssertionError) as exc:  # pragma: no cover
                    errors.append(exc)

        t = threading.Thread(target=_reader)
        t.start()
        try:
            for i in range(1, 8):
                store.save_atomic(vectors=v1, entries=[_entry(f"c{i}", f"v{i}")], model="nomic")
        finally:
            stop.set()
            t.join(timeout=5)
        assert errors == []


class TestOllamaConcurrencyGuardM3:
    def test_shared_singleton_and_release_on_exception(self) -> None:
        g1 = get_ollama_guard()
        g2 = get_ollama_guard()
        assert g1 is g2
        assert g1.max_concurrent == 1

        guard = OllamaConcurrencyGuard(max_concurrent=1, wait_timeout_seconds=0.05)
        with pytest.raises(RuntimeError, match="boom"), guard.acquire():
            raise RuntimeError("boom")

        # Permit must have been released on exception
        with guard.acquire():
            pass

    def test_queue_timeout_raises_ollama_busy_error(self) -> None:
        guard = OllamaConcurrencyGuard(max_concurrent=1, wait_timeout_seconds=0.05)
        entered = threading.Event()
        release = threading.Event()

        def _holder() -> None:
            with guard.acquire():
                entered.set()
                release.wait(timeout=2)

        t = threading.Thread(target=_holder)
        t.start()
        assert entered.wait(timeout=1)
        try:
            with pytest.raises(OllamaBusyError, match="busy"), guard.acquire():
                pass  # pragma: no cover
        finally:
            release.set()
            t.join(timeout=2)

    def test_all_four_clients_map_busy_error_safely(self) -> None:
        busy_guard = OllamaConcurrencyGuard(max_concurrent=1, wait_timeout_seconds=0.01)
        with busy_guard.acquire(), patch(
            "app.rag.embeddings.get_ollama_guard", return_value=busy_guard
        ), patch(
            "app.rag.generation.get_ollama_guard", return_value=busy_guard
        ), patch(
            "app.services.intelligence_qa.get_ollama_guard", return_value=busy_guard
        ), patch(
            "app.services.assistant.get_ollama_guard", return_value=busy_guard
        ):
            dummy_client = httpx.Client(
                transport=httpx.MockTransport(lambda r: httpx.Response(200))
            )
            with pytest.raises(EmbeddingServiceError, match="busy"):
                OllamaEmbeddingClient(client=dummy_client).embed_texts(["hi"])
            with pytest.raises(GenerationServiceError, match="busy"):
                OllamaGenerationClient(client=dummy_client).generate_json(
                    system_prompt="s", user_prompt="u"
                )
            with pytest.raises(OperationalLLMError, match="busy"):
                OllamaOperationalRouter(client=dummy_client).route_question("q")
            with pytest.raises(AssistantRouterError, match="busy"):
                OllamaAssistantRouter(client=dummy_client).route_question("q")

    def test_sequential_multi_stage_calls_do_not_deadlock(self) -> None:
        # Uses real shared guard (max_concurrent=1) sequentially across router -> embed -> gen
        router_c = httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200, json={"message": {"content": json.dumps({"route": "documents_rag"})}}
                )
            )
        )
        embed_c = httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"embeddings": [[1.0] + [0.0] * 767]})
            )
        )
        gen_c = httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    json={
                        "message": {
                            "content": json.dumps(
                                {"abstained": False, "answer": "ok", "cited_sources": ["S1"]}
                            )
                        }
                    },
                )
            )
        )
        t0 = time.perf_counter()
        plan = OllamaAssistantRouter(client=router_c).route_question("Laser?")
        vec = OllamaEmbeddingClient(client=embed_c).embed_texts(["Laser?"])
        gen = OllamaGenerationClient(client=gen_c).generate_json(
            system_prompt="s", user_prompt="u"
        )
        assert plan.route == "documents_rag"
        assert vec.shape == (1, 768)
        assert gen.answer == "ok"
        assert (time.perf_counter() - t0) < 2.0
