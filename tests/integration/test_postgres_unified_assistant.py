"""PostgreSQL runtime integration tests for Phase 9.6 POST /api/v1/assistant/ask.

Uses real ``makerspace_v2_test`` / ``makerspace_v2_test_runtime``, real RAG indexing/QA,
and real Phase 9.4 operational intelligence aggregations; mocks ONLY local Ollama HTTP.
"""

import json
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import numpy as np
import pytest
from app.api.assistant import get_assistant_router_client
from app.api.documents import (
    get_document_storage,
    get_embedding_client,
    get_generation_client,
    get_vector_store,
)
from app.api.intelligence import get_operational_router_client
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.permissions import (
    PERM_DOCUMENTS_MANAGE,
    PERM_DOCUMENTS_READ,
    PERM_REPORTS_READ,
)
from app.core.rate_limit import login_rate_limiter
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    AuditLog,
    Category,
    Permission,
    RagDocument,
    RagDocumentVersion,
    Resource,
    ResourceRequest,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)
from app.rag.embeddings import OllamaEmbeddingClient
from app.rag.generation import OllamaGenerationClient
from app.rag.storage import LocalDocumentStorage
from app.rag.vector_store import FaissVectorStore
from app.services.assistant import OllamaAssistantRouter
from app.services.intelligence_qa import OllamaOperationalRouter
from conftest import make_unique_suffix
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, delete, select, text
from sqlalchemy.orm import Session, sessionmaker


def _unit_vec(dim: int = 768) -> list[float]:
    arr = np.zeros(dim, dtype=np.float32)
    arr[0] = 1.0
    return arr.tolist()


def _mock_embedder() -> OllamaEmbeddingClient:
    def _h(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "nomic-embed-text:latest"}]})
        batch = json.loads(request.content.decode("utf-8"))["input"]
        return httpx.Response(200, json={"embeddings": [_unit_vec() for _ in batch]})

    return OllamaEmbeddingClient(client=httpx.Client(transport=httpx.MockTransport(_h)))


def _mock_gen() -> OllamaGenerationClient:
    def _h(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "abstained": False,
                            "answer": "Leave the exhaust fan running for two minutes.",
                            "cited_sources": ["S1"],
                        }
                    )
                }
            },
        )

    return OllamaGenerationClient(client=httpx.Client(transport=httpx.MockTransport(_h)))


def _mock_assistant_router(route: str, *, available: bool = True) -> OllamaAssistantRouter:
    def _h(request: httpx.Request) -> httpx.Response:
        if not available:
            raise httpx.ConnectError("refused")
        return httpx.Response(
            200,
            json={"message": {"content": json.dumps({"route": route, "reason": "Test reason"})}},
        )

    return OllamaAssistantRouter(client=httpx.Client(transport=httpx.MockTransport(_h)))


def _mock_op_router() -> OllamaOperationalRouter:
    def _h(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps({"operation": "requests_summary", "days": None})
                }
            },
        )

    return OllamaOperationalRouter(client=httpx.Client(transport=httpx.MockTransport(_h)))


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
    assistant_router: OllamaAssistantRouter,
) -> TestClient:
    app = create_app()
    sf = sessionmaker(bind=rt_engine, autoflush=False, expire_on_commit=False)
    dev_settings = Settings(
        _env_file=None,
        environment="development",
        rag_storage_dir=str(storage_dir),
        rag_index_dir=str(index_dir),
    )

    def _override_db() -> Generator[Session, None, None]:
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: dev_settings
    app.dependency_overrides[get_document_storage] = lambda: LocalDocumentStorage(storage_dir)
    app.dependency_overrides[get_embedding_client] = _mock_embedder
    app.dependency_overrides[get_vector_store] = lambda: FaissVectorStore(index_dir)
    app.dependency_overrides[get_generation_client] = _mock_gen
    app.dependency_overrides[get_assistant_router_client] = lambda: assistant_router
    app.dependency_overrides[get_operational_router_client] = _mock_op_router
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


def test_unified_assistant_routing_permissions_csrf_and_errors(
    rt_engine: Engine,
    pg_engine: Engine,
    tmp_path: Path,
) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    storage_dir = tmp_path / "docs"
    index_dir = tmp_path / "faiss"
    now = datetime.now(UTC)

    user_ids, role_ids, created_perm_ids = [], [], []
    cat_ids, res_ids, req_ids = [], [], []

    with Session(pg_engine) as db:
        perm_map: dict[str, Permission] = {}
        for code in (PERM_DOCUMENTS_READ, PERM_DOCUMENTS_MANAGE, PERM_REPORTS_READ):
            p = db.execute(select(Permission).where(Permission.code == code)).scalar_one_or_none()
            if p is None:
                p = Permission(code=code)
                db.add(p)
                db.flush()
                created_perm_ids.append(p.id)
            perm_map[code] = p

        doc_role = Role(name=f"ua_doc_{suffix}")
        rep_role = Role(name=f"ua_rep_{suffix}")
        db.add_all([doc_role, rep_role])
        db.flush()
        role_ids.extend([doc_role.id, rep_role.id])
        db.add_all(
            [
                RolePermission(role_id=doc_role.id, permission_id=perm_map[PERM_DOCUMENTS_READ].id),
                RolePermission(
                    role_id=doc_role.id, permission_id=perm_map[PERM_DOCUMENTS_MANAGE].id
                ),
                RolePermission(role_id=rep_role.id, permission_id=perm_map[PERM_REPORTS_READ].id),
            ]
        )

        pw_hash = hash_password(password)
        doc_user = User(
            full_name="UA Doc User",
            email=f"ua-doc-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        rep_user = User(
            full_name="UA Rep User",
            email=f"ua-rep-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([doc_user, rep_user])
        db.flush()
        user_ids.extend([doc_user.id, rep_user.id])
        db.add_all(
            [
                UserRole(user_id=doc_user.id, role_id=doc_role.id),
                UserRole(user_id=rep_user.id, role_id=rep_role.id),
            ]
        )

        cat = Category(name=f"UA {suffix}", slug=f"ua-{suffix}")
        db.add(cat)
        db.flush()
        cat_ids.append(cat.id)
        res = Resource(
            category_id=cat.id,
            sku=f"UA-R-{suffix}",
            name="UA PLA",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="spool",
            on_hand_qty=Decimal(5),
        )
        db.add(res)
        db.flush()
        res_ids.append(res.id)
        rq = ResourceRequest(
            request_number=f"UA-RQ-{suffix}",
            requester_id=doc_user.id,
            status="submitted",
            submitted_at=now - timedelta(hours=2),
            created_at=now - timedelta(hours=2),
        )
        db.add(rq)
        db.flush()
        req_ids.append(rq.id)
        db.commit()

    try:
        # 1. Seed one document + FAISS index via doc_user
        doc_rag_client = _make_client(
            rt_engine, storage_dir, index_dir, _mock_assistant_router("documents_rag")
        )
        # Unauthenticated -> 401
        assert (
            doc_rag_client.post(
                "/api/v1/assistant/ask", json={"question": "Laser safety?"}
            ).status_code
            == 401
        )

        doc_headers = _login(doc_rag_client, f"ua-doc-{suffix}@example.edu", password)
        # Missing CSRF -> 403
        assert (
            doc_rag_client.post(
                "/api/v1/assistant/ask",
                json={"question": "Laser safety?"},
                headers={"Origin": "http://localhost:5173"},
            ).status_code
            == 403
        )

        up = doc_rag_client.post(
            "/api/v1/documents",
            data={"title": "Laser Safety SOP", "category": "safety"},
            files={
                "file": (
                    "laser.txt",
                    b"[Page 1]\n\n[Section: Exhaust]\n\nLeave exhaust on for two minutes.",
                    "text/plain",
                )
            },
            headers=doc_headers,
        )
        assert up.status_code == 201, up.text
        reb = doc_rag_client.post("/api/v1/documents/index/rebuild", headers=doc_headers)
        assert reb.status_code == 200, reb.text

        # 2. doc_user asks doc question -> 200 with citation
        r_doc = doc_rag_client.post(
            "/api/v1/assistant/ask",
            json={"question": "How long should exhaust stay on?"},
            headers=doc_headers,
        )
        assert r_doc.status_code == 200, r_doc.text
        body_doc = r_doc.json()
        assert body_doc["source"] == "documents_rag"
        assert body_doc["status"] == "answered"
        assert len(body_doc["citations"]) == 1
        assert body_doc["citations"][0]["title"] == "Laser Safety SOP"

        # 3. doc_user lacks reports.read -> operational question returns 403 (no fallback)
        doc_op_client = _make_client(
            rt_engine,
            storage_dir,
            index_dir,
            _mock_assistant_router("operational_intelligence"),
        )
        doc_op_hdrs = _login(doc_op_client, f"ua-doc-{suffix}@example.edu", password)
        assert (
            doc_op_client.post(
                "/api/v1/assistant/ask",
                json={"question": "How many pending requests?"},
                headers=doc_op_hdrs,
            ).status_code
            == 403
        )

        # 4. rep_user asks operational question -> 200 with real DB data
        rep_hdrs = _login(doc_op_client, f"ua-rep-{suffix}@example.edu", password)
        r_op = doc_op_client.post(
            "/api/v1/assistant/ask",
            json={"question": "How many requests are pending approval?"},
            headers=rep_hdrs,
        )
        assert r_op.status_code == 200, r_op.text
        body_op = r_op.json()
        assert body_op["source"] == "operational_intelligence"
        assert body_op["status"] == "answered"
        assert body_op["operation"] == "requests_summary"
        assert body_op["data"]["pending_approval_count"] == 1

        # 5. rep_user lacks documents.read -> doc question returns 403 (no fallback)
        rep_doc_hdrs = _login(doc_rag_client, f"ua-rep-{suffix}@example.edu", password)
        assert (
            doc_rag_client.post(
                "/api/v1/assistant/ask",
                json={"question": "Laser safety procedure?"},
                headers=rep_doc_hdrs,
            ).status_code
            == 403
        )

        # 6. Ambiguous & unsupported -> 200 with source="none"
        for rt in ("clarification_needed", "unsupported"):
            c_rt = _make_client(rt_engine, storage_dir, index_dir, _mock_assistant_router(rt))
            h_rt = _login(c_rt, f"ua-doc-{suffix}@example.edu", password)
            rr = c_rt.post(
                "/api/v1/assistant/ask", json={"question": "ambiguous or bad"}, headers=h_rt
            )
            assert rr.status_code == 200
            assert rr.json()["source"] == "none"
            assert rr.json()["status"] == rt

        # 7. Deterministic ambiguity guard returns clarification even if Ollama is unavailable
        down_c = _make_client(
            rt_engine, storage_dir, index_dir, _mock_assistant_router("unsupported", available=False)
        )
        down_h = _login(down_c, f"ua-doc-{suffix}@example.edu", password)
        r_amb = down_c.post(
            "/api/v1/assistant/ask",
            json={"question": "Show me the numbers."},
            headers=down_h,
        )
        assert r_amb.status_code == 200
        assert r_amb.json()["source"] == "none"
        assert r_amb.json()["status"] == "clarification_needed"
        assert r_amb.json()["model"] == "deterministic_guard"

        # Specific question when Ollama is unavailable -> 503
        assert (
            down_c.post(
                "/api/v1/assistant/ask", json={"question": "Laser?"}, headers=down_h
            ).status_code
            == 503
        )
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(RagDocumentVersion))
            cl.execute(delete(RagDocument))
            cl.execute(delete(ResourceRequest).where(ResourceRequest.id.in_(req_ids)))
            cl.execute(delete(Resource).where(Resource.id.in_(res_ids)))
            cl.execute(delete(Category).where(Category.id.in_(cat_ids)))
            cl.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cl.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            cl.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            if created_perm_ids:
                cl.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            cl.execute(delete(Role).where(Role.id.in_(role_ids)))
            cl.execute(delete(User).where(User.id.in_(user_ids)))
            cl.commit()
