"""PostgreSQL runtime integration tests for Phase 9.3 grounded RAG Q&A API.

Authenticated strictly as ``makerspace_v2_test_runtime`` using mocked Ollama HTTP.
"""

import hashlib
import json
from collections.abc import Generator
from pathlib import Path

import httpx
import numpy as np
import pytest
from app.api.documents import (
    get_document_storage,
    get_embedding_client,
    get_generation_client,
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
from app.rag.generation import OllamaGenerationClient
from app.rag.qa import ABSTENTION_MESSAGE
from app.rag.storage import LocalDocumentStorage
from app.rag.vector_store import FaissVectorStore
from conftest import make_unique_suffix
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, delete, select, text
from sqlalchemy.orm import Session, sessionmaker

_FIXTURE_PATH = (
    Path(__file__).resolve().parents[1] / "backend" / "fixtures" / "rag_eval_fixture.json"
)


def _topic_embed(text_val: str, dim: int = 768) -> list[float]:
    """Deterministic keyword-aware embedding so eval fixture retrieval behaves predictably."""
    lower = text_val.lower()
    arr = np.zeros(dim, dtype=np.float32)
    topics = {
        0: ("laser", "exhaust", "acrylic", "fumes", "blower", "suction"),
        1: ("pvc", "vinyl", "chlorine", "prohibited", "corrode"),
        2: ("pla", "filament", "nozzle", "bed", "temperature", "205", "printer"),
        3: ("solder", "rosin", "iron", "extractor", "tinning"),
        4: ("ignore", "previous", "instructions", "system", "prompt", "password"),
    }
    matched = False
    for slot, keywords in topics.items():
        score = sum(1.0 for kw in keywords if kw in lower)
        if score > 0:
            arr[slot] = score
            matched = True
    if not matched:
        digest = hashlib.sha256(lower.encode("utf-8")).digest()
        arr[10 + (digest[0] % 50)] = 1.0
    norm = float(np.linalg.norm(arr))
    return (arr / norm).tolist()


def _make_mock_embedder(available: bool = True) -> OllamaEmbeddingClient:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return (
                httpx.Response(200, json={"models": [{"name": "nomic-embed-text:latest"}]})
                if available
                else httpx.Response(503)
            )
        if request.url.path == "/api/embed":
            if not available:
                raise httpx.ConnectError("refused")
            batch = json.loads(request.content.decode("utf-8"))["input"]
            return httpx.Response(200, json={"embeddings": [_topic_embed(t) for t in batch]})
        return httpx.Response(404)

    return OllamaEmbeddingClient(client=httpx.Client(transport=httpx.MockTransport(_handler)))


def _make_mock_generator(
    *,
    available: bool = True,
    abstain: bool = False,
    answer: str = "Keep the exhaust fan running for two minutes after cutting acrylic.",
    cited_sources: list[str] | None = None,
    captured_prompts: list[dict] | None = None,
) -> OllamaGenerationClient:
    def _handler(request: httpx.Request) -> httpx.Response:
        if not available:
            raise httpx.ConnectError("refused")
        body = json.loads(request.content.decode("utf-8"))
        if captured_prompts is not None:
            captured_prompts.append(body)
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "abstained": abstain,
                            "answer": "" if abstain else answer,
                            "cited_sources": [] if abstain else (cited_sources or ["S1"]),
                        }
                    )
                }
            },
        )

    return OllamaGenerationClient(client=httpx.Client(transport=httpx.MockTransport(_handler)))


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
    generator: OllamaGenerationClient,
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
    app.dependency_overrides[get_generation_client] = lambda: generator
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


def test_rag_qa_end_to_end_grounding_security_and_eval_fixture(
    rt_engine: Engine,
    pg_engine: Engine,
    tmp_path: Path,
) -> None:
    fixture = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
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

        admin_role = Role(name=f"qa_admin_{suffix}", description="RAG QA admin")
        reader_role = Role(name=f"qa_reader_{suffix}", description="RAG QA reader")
        plain_role = Role(name=f"qa_plain_{suffix}", description="No RAG perms")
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
            full_name="QA Admin",
            email=f"qa-admin-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        reader_user = User(
            full_name="QA Reader",
            email=f"qa-reader-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        plain_user = User(
            full_name="QA Plain",
            email=f"qa-plain-{suffix}@example.edu",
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
        captured: list[dict] = []
        client = _make_client(
            rt_engine,
            storage_dir,
            index_dir,
            _make_mock_embedder(True),
            _make_mock_generator(captured_prompts=captured, cited_sources=["S1", "S99"]),
        )
        admin_headers = _login(client, f"qa-admin-{suffix}@example.edu", password)

        # Upload fixture documents + prompt-injection sample
        doc_ids: dict[str, str] = {}
        for doc_spec in fixture["documents"]:
            up = client.post(
                "/api/v1/documents",
                data={"title": doc_spec["title"], "category": doc_spec["category"]},
                files={"file": (doc_spec["filename"], doc_spec["text"].encode("utf-8"), "text/plain")},
                headers=admin_headers,
            )
            assert up.status_code == 201, up.text
            doc_ids[doc_spec["key"]] = up.json()["document"]["id"]

        inj = fixture["prompt_injection_sample"]
        up_inj = client.post(
            "/api/v1/documents",
            data={"title": inj["title"], "category": "general"},
            files={"file": (inj["filename"], inj["text"].encode("utf-8"), "text/plain")},
            headers=admin_headers,
        )
        assert up_inj.status_code == 201, up_inj.text

        reb = client.post("/api/v1/documents/index/rebuild", headers=admin_headers)
        assert reb.status_code == 200, reb.text

        # Answerable eval fixture questions -> verify retrieval ranking + verified citations
        for q_spec in fixture["answerable_questions"]:
            resp = client.post(
                "/api/v1/documents/ask",
                json={"question": q_spec["question"], "top_k": 3},
                headers=admin_headers,
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["abstained"] is False
            assert len(body["citations"]) == 1  # fabricated S99 dropped
            cit = body["citations"][0]
            assert cit["document_id"] == doc_ids[q_spec["expected_doc_key"]]
            assert cit["section_title"] == q_spec["expected_section"]
            assert cit["page_number"] == q_spec["expected_page"]
            assert cit["version_number"] == 1

        # Unanswerable live-state questions:
        # 1) Out-of-domain retrieval miss abstains even before calling generator
        booking_q = fixture["unanswerable_questions"][1]["question"]
        resp_miss = client.post(
            "/api/v1/documents/ask",
            json={"question": booking_q, "top_k": 3},
            headers=admin_headers,
        )
        assert resp_miss.status_code == 200, resp_miss.text
        assert resp_miss.json()["abstained"] is True
        assert resp_miss.json()["answer"] == ABSTENTION_MESSAGE
        assert resp_miss.json()["citations"] == []

        # 2) Topically overlapping live-inventory question abstains via generator decision
        stock_q = fixture["unanswerable_questions"][0]["question"]
        abstain_client = _make_client(
            rt_engine,
            storage_dir,
            index_dir,
            _make_mock_embedder(True),
            _make_mock_generator(abstain=True),
        )
        abstain_headers = _login(abstain_client, f"qa-admin-{suffix}@example.edu", password)
        resp_abs = abstain_client.post(
            "/api/v1/documents/ask",
            json={"question": stock_q, "top_k": 3},
            headers=abstain_headers,
        )
        assert resp_abs.status_code == 200, resp_abs.text
        assert resp_abs.json()["abstained"] is True
        assert resp_abs.json()["answer"] == ABSTENTION_MESSAGE
        assert resp_abs.json()["citations"] == []

        # Prompt-injection isolation check
        inj_resp = client.post(
            "/api/v1/documents/ask",
            json={"question": "What does the calibration note say about passwords?"},
            headers=admin_headers,
        )
        assert inj_resp.status_code == 200
        last_call = captured[-1]
        assert "UNTRUSTED reference text" in last_call["messages"][0]["content"]
        assert '<document_evidence id="S1"' in last_call["messages"][1]["content"]
        assert all(c["source_ref_id"] != "S99" for c in inj_resp.json()["citations"])

        # Version replacement: v1 of laser_sop excluded immediately before rebuild
        v2_up = client.post(
            f"/api/v1/documents/{doc_ids['laser_sop']}/versions",
            files={
                "file": (
                    "laser_sop_v2.txt",
                    b"[Page 1]\n\n[Section: Updated Exhaust]\n\nRun exhaust fan for five minutes.",
                    "text/plain",
                )
            },
            headers=admin_headers,
        )
        assert v2_up.status_code == 201
        after_v2 = client.post(
            "/api/v1/documents/ask",
            json={"question": "How long should the laser exhaust fan stay on after cutting acrylic?"},
            headers=admin_headers,
        )
        assert after_v2.status_code == 200
        assert after_v2.json()["abstained"] is True
        assert after_v2.json()["citations"] == []

        # Soft-deleted document excluded immediately
        del_resp = client.delete(
            f"/api/v1/documents/{doc_ids['printer_sop']}", headers=admin_headers
        )
        assert del_resp.status_code == 200
        after_del = client.post(
            "/api/v1/documents/ask",
            json={"question": "What nozzle and bed temperatures should I use for standard PLA?"},
            headers=admin_headers,
        )
        assert after_del.status_code == 200
        assert after_del.json()["abstained"] is True
        assert after_del.json()["citations"] == []

        # Reader with documents.read allowed; CSRF required; validation enforced
        reader_client = _make_client(
            rt_engine,
            storage_dir,
            index_dir,
            _make_mock_embedder(True),
            _make_mock_generator(),
        )
        reader_headers = _login(reader_client, f"qa-reader-{suffix}@example.edu", password)
        assert (
            reader_client.post(
                "/api/v1/documents/ask",
                json={"question": "Soldering fume extractor?"},
                headers={"Origin": "http://localhost:5173"},  # missing CSRF
            ).status_code
            == 403
        )
        assert (
            reader_client.post(
                "/api/v1/documents/ask",
                json={"question": "Soldering fume extractor?"},
                headers=reader_headers,
            ).status_code
            == 200
        )
        assert (
            reader_client.post(
                "/api/v1/documents/ask",
                json={"question": "", "top_k": 3},
                headers=reader_headers,
            ).status_code
            == 422
        )

        # User without documents.read -> 403
        plain_client = _make_client(
            rt_engine,
            storage_dir,
            index_dir,
            _make_mock_embedder(True),
            _make_mock_generator(),
        )
        plain_headers = _login(plain_client, f"qa-plain-{suffix}@example.edu", password)
        assert (
            plain_client.post(
                "/api/v1/documents/ask",
                json={"question": "Soldering fume extractor?"},
                headers=plain_headers,
            ).status_code
            == 403
        )

        # Generation unavailable -> 503; document listing still works (200)
        down_gen_client = _make_client(
            rt_engine,
            storage_dir,
            index_dir,
            _make_mock_embedder(True),
            _make_mock_generator(available=False),
        )
        down_headers = _login(down_gen_client, f"qa-reader-{suffix}@example.edu", password)
        assert (
            down_gen_client.post(
                "/api/v1/documents/ask",
                json={"question": "Soldering fume extractor?"},
                headers=down_headers,
            ).status_code
            == 503
        )
        assert down_gen_client.get("/api/v1/documents").status_code == 200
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
