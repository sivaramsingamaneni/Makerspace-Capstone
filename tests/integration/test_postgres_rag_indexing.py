"""PostgreSQL runtime integration tests for Phase 9.2 RAG indexing & search APIs.

Authenticated strictly as ``makerspace_v2_test_runtime`` using mocked Ollama HTTP.
"""

import hashlib
import io
import json
from collections.abc import Generator
from pathlib import Path

import httpx
import numpy as np
import pytest
from app.api.documents import (
    get_document_storage,
    get_embedding_client,
    get_vector_store,
)
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.permissions import DOCUMENT_PERMISSIONS, PERM_DOCUMENTS_READ
from app.core.rate_limit import login_rate_limiter
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    AuditLog,
    Permission,
    RagDocument,
    RagDocumentVersion,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)
from app.rag.embeddings import OllamaEmbeddingClient
from app.rag.storage import LocalDocumentStorage
from app.rag.vector_store import FaissVectorStore
from conftest import make_unique_suffix
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import Engine, create_engine, delete, select, text
from sqlalchemy.orm import Session, sessionmaker


def _deterministic_embed(text_val: str, dim: int = 768) -> list[float]:
    digest = hashlib.sha256(text_val.encode("utf-8")).digest()
    arr = np.zeros(dim, dtype=np.float32)
    for i in range(16):
        idx = int.from_bytes(digest[i * 2 : i * 2 + 2], "big") % dim
        arr[idx] += 1.0 + (digest[i] / 255.0)
    norm = float(np.linalg.norm(arr))
    return (arr / norm).tolist()


def _make_mock_embedder(available: bool = True) -> OllamaEmbeddingClient:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            if not available:
                return httpx.Response(503, text="ollama down")
            return httpx.Response(200, json={"models": [{"name": "nomic-embed-text:latest"}]})
        if request.url.path == "/api/embed":
            if not available:
                raise httpx.ConnectError("connection refused")
            body = json.loads(request.content.decode("utf-8"))
            batch = body["input"]
            return httpx.Response(
                200,
                json={"embeddings": [_deterministic_embed(t) for t in batch]},
            )
        return httpx.Response(404)

    return OllamaEmbeddingClient(
        client=httpx.Client(transport=httpx.MockTransport(_handler))
    )


def _blank_pdf_bytes() -> bytes:
    w = PdfWriter()
    w.add_blank_page(width=100, height=100)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


@pytest.fixture(scope="module")
def rt_engine() -> Generator[Engine, None, None]:
    url = validate_v2_test_database_target(get_settings().test_runtime_database_url)
    engine = create_engine(url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            db_name, db_user = conn.execute(
                text("SELECT current_database(), current_user")
            ).one()
        assert db_name == "makerspace_v2_test"
        assert db_user == "makerspace_v2_test_runtime"
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> Generator[None, None, None]:
    login_rate_limiter.reset()
    yield
    login_rate_limiter.reset()


def _make_client(
    rt_engine: Engine,
    storage_dir: Path,
    index_dir: Path,
    embedder: OllamaEmbeddingClient,
) -> TestClient:
    app = create_app()
    session_factory = sessionmaker(bind=rt_engine, autoflush=False, expire_on_commit=False)
    dev_settings = Settings(
        _env_file=None,
        environment="development",
        rag_storage_dir=str(storage_dir),
        rag_index_dir=str(index_dir),
    )

    def _override_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: dev_settings
    app.dependency_overrides[get_document_storage] = lambda: LocalDocumentStorage(storage_dir)
    app.dependency_overrides[get_embedding_client] = lambda: embedder
    app.dependency_overrides[get_vector_store] = lambda: FaissVectorStore(index_dir)
    return TestClient(app)


def _login(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers={"Origin": "http://localhost:5173"},
    )
    assert resp.status_code == 200, resp.text
    return {
        "Origin": "http://localhost:5173",
        "X-CSRF-Token": str(resp.json()["csrf_token"]),
    }


def test_rag_indexing_dedupe_versioning_deletion_and_auth(
    rt_engine: Engine,
    pg_engine: Engine,
    tmp_path: Path,
) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    storage_dir = tmp_path / "docs"
    index_dir = tmp_path / "faiss"

    user_ids: list = []
    role_ids: list = []
    created_perm_ids: list = []

    with Session(pg_engine) as seed_db:
        perm_map: dict[str, Permission] = {}
        for code in DOCUMENT_PERMISSIONS:
            existing = seed_db.execute(
                select(Permission).where(Permission.code == code)
            ).scalar_one_or_none()
            if existing is None:
                existing = Permission(code=code)
                seed_db.add(existing)
                seed_db.flush()
                created_perm_ids.append(existing.id)
            perm_map[code] = existing

        admin_role = Role(name=f"idx_admin_{suffix}", description="RAG index admin")
        reader_role = Role(name=f"idx_reader_{suffix}", description="RAG reader")
        plain_role = Role(name=f"idx_plain_{suffix}", description="No RAG perms")
        seed_db.add_all([admin_role, reader_role, plain_role])
        seed_db.flush()
        role_ids.extend([admin_role.id, reader_role.id, plain_role.id])

        for p in perm_map.values():
            seed_db.add(RolePermission(role_id=admin_role.id, permission_id=p.id))
        seed_db.add(
            RolePermission(role_id=reader_role.id, permission_id=perm_map[PERM_DOCUMENTS_READ].id)
        )

        pw_hash = hash_password(password)
        admin_user = User(
            full_name="Idx Admin",
            email=f"idx-admin-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        reader_user = User(
            full_name="Idx Reader",
            email=f"idx-reader-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        plain_user = User(
            full_name="Idx Plain",
            email=f"idx-plain-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        seed_db.add_all([admin_user, reader_user, plain_user])
        seed_db.flush()
        user_ids.extend([admin_user.id, reader_user.id, plain_user.id])

        seed_db.add_all(
            [
                UserRole(user_id=admin_user.id, role_id=admin_role.id),
                UserRole(user_id=reader_user.id, role_id=reader_role.id),
                UserRole(user_id=plain_user.id, role_id=plain_role.id),
            ]
        )
        seed_db.commit()

    try:
        client = _make_client(rt_engine, storage_dir, index_dir, _make_mock_embedder(True))
        admin_headers = _login(client, f"idx-admin-{suffix}@example.edu", password)

        # Uninitialized status
        st0 = client.get("/api/v1/documents/index/status")
        assert st0.status_code == 200
        assert st0.json()["ready"] is False

        # Upload two documents with identical text (cross-doc dedupe) + one blank PDF (skipped)
        shared_text = b"Laser cutter exhaust fan must run for two minutes after cutting acrylic."
        r1 = client.post(
            "/api/v1/documents",
            data={"title": "Laser SOP A", "category": "safety"},
            files={"file": ("laser_a.txt", shared_text, "text/plain")},
            headers=admin_headers,
        )
        assert r1.status_code == 201, r1.text
        doc1_id = r1.json()["document"]["id"]

        r2 = client.post(
            "/api/v1/documents",
            data={"title": "Laser SOP B", "category": "sop"},
            files={"file": ("laser_b.txt", shared_text, "text/plain")},
            headers=admin_headers,
        )
        assert r2.status_code == 201, r2.text
        doc2_id = r2.json()["document"]["id"]

        r3 = client.post(
            "/api/v1/documents",
            data={"title": "Blank PDF", "category": "general"},
            files={"file": ("blank.pdf", _blank_pdf_bytes(), "application/pdf")},
            headers=admin_headers,
        )
        assert r3.status_code == 201, r3.text

        # Rebuild index
        reb = client.post("/api/v1/documents/index/rebuild", headers=admin_headers)
        assert reb.status_code == 200, reb.text
        body = reb.json()
        assert body["status"]["ready"] is True
        assert body["status"]["dimension"] == 768
        assert body["active_document_count"] == 3
        assert body["skipped_documents"] == 1
        assert body["deduplicated_chunks"] == 1
        assert body["indexed_chunk_count"] == 1

        # Search returns deduplicated chunk with BOTH source refs
        s1 = client.post(
            "/api/v1/documents/search",
            json={"query": shared_text.decode("utf-8"), "top_k": 5},
            headers=admin_headers,
        )
        assert s1.status_code == 200, s1.text
        assert s1.json()["total"] == 1
        source_doc_ids = {src["document_id"] for src in s1.json()["results"][0]["sources"]}
        assert source_doc_ids == {doc1_id, doc2_id}

        # Category filter narrows to doc1 only
        s_cat = client.post(
            "/api/v1/documents/search",
            json={"query": shared_text.decode("utf-8"), "top_k": 5, "category": "safety"},
            headers=admin_headers,
        )
        assert s_cat.status_code == 200
        assert [src["document_id"] for src in s_cat.json()["results"][0]["sources"]] == [doc1_id]

        # Upload v2 of doc1 -> BEFORE rebuild, old v1 ref for doc1 must NOT be returned
        v2_text = b"Updated v2 procedure: inspect mirrors and lens before every laser job."
        rv2 = client.post(
            f"/api/v1/documents/{doc1_id}/versions",
            files={"file": ("laser_a_v2.txt", v2_text, "text/plain")},
            headers=admin_headers,
        )
        assert rv2.status_code == 201, rv2.text

        s_before_reb = client.post(
            "/api/v1/documents/search",
            json={"query": shared_text.decode("utf-8"), "top_k": 5},
            headers=admin_headers,
        )
        assert s_before_reb.status_code == 200
        assert [src["document_id"] for src in s_before_reb.json()["results"][0]["sources"]] == [
            doc2_id
        ]

        # Soft-delete doc2 -> its chunks must NEVER be returned even before rebuild
        d2 = client.delete(f"/api/v1/documents/{doc2_id}", headers=admin_headers)
        assert d2.status_code == 200, d2.text
        s_after_del = client.post(
            "/api/v1/documents/search",
            json={"query": shared_text.decode("utf-8"), "top_k": 5},
            headers=admin_headers,
        )
        assert s_after_del.status_code == 200
        assert s_after_del.json()["total"] == 0

        # Rebuild after v2 + deletion -> only doc1 v2 indexed
        reb2 = client.post("/api/v1/documents/index/rebuild", headers=admin_headers)
        assert reb2.status_code == 200
        assert reb2.json()["indexed_chunk_count"] == 1
        s_v2 = client.post(
            "/api/v1/documents/search",
            json={"query": v2_text.decode("utf-8"), "top_k": 5},
            headers=admin_headers,
        )
        assert s_v2.status_code == 200
        assert s_v2.json()["total"] == 1
        assert s_v2.json()["results"][0]["sources"][0]["version_number"] == 2

        # Reader can check status and search, but cannot rebuild
        reader_client = _make_client(rt_engine, storage_dir, index_dir, _make_mock_embedder(True))
        reader_headers = _login(reader_client, f"idx-reader-{suffix}@example.edu", password)
        assert reader_client.get("/api/v1/documents/index/status").status_code == 200
        assert (
            reader_client.post(
                "/api/v1/documents/search",
                json={"query": "mirrors", "top_k": 3},
                headers=reader_headers,
            ).status_code
            == 200
        )
        assert (
            reader_client.post("/api/v1/documents/index/rebuild", headers=reader_headers).status_code
            == 403
        )

        # User without documents.read gets 403 on status and search
        plain_client = _make_client(rt_engine, storage_dir, index_dir, _make_mock_embedder(True))
        plain_headers = _login(plain_client, f"idx-plain-{suffix}@example.edu", password)
        assert plain_client.get("/api/v1/documents/index/status").status_code == 403
        assert (
            plain_client.post(
                "/api/v1/documents/search",
                json={"query": "mirrors", "top_k": 3},
                headers=plain_headers,
            ).status_code
            == 403
        )

        # Ollama unavailable -> 503 and existing index remains intact
        down_client = _make_client(rt_engine, storage_dir, index_dir, _make_mock_embedder(False))
        down_headers = _login(down_client, f"idx-admin-{suffix}@example.edu", password)
        assert (
            down_client.post("/api/v1/documents/index/rebuild", headers=down_headers).status_code
            == 503
        )
        assert (
            down_client.post(
                "/api/v1/documents/search",
                json={"query": "mirrors", "top_k": 3},
                headers=down_headers,
            ).status_code
            == 503
        )
        assert down_client.get("/api/v1/documents/index/status").json()["ready"] is True
    finally:
        with Session(pg_engine) as cleanup_db:
            cleanup_db.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cleanup_db.execute(delete(RagDocumentVersion))
            cleanup_db.execute(delete(RagDocument))
            cleanup_db.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cleanup_db.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            cleanup_db.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            if created_perm_ids:
                cleanup_db.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            cleanup_db.execute(delete(Role).where(Role.id.in_(role_ids)))
            cleanup_db.execute(delete(User).where(User.id.in_(user_ids)))
            cleanup_db.commit()
