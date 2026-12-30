"""Keep full-app and non-vector requests independent of FAISS initialization."""

import builtins
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import numpy as np
import pytest
from app.api import assistant, documents
from app.api.deps import get_current_user, require_csrf
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.permissions import (
    PERM_DOCUMENTS_MANAGE,
    PERM_DOCUMENTS_READ,
    PERM_INVENTORY_READ,
    PERM_REPORTS_READ,
)
from app.rag.vector_store import FaissVectorStore, ManifestEntry, VectorStoreError
from app.schemas.assistant import AssistantRoutePlan
from app.schemas.intelligence import IntelligenceAskResponse
from fastapi.testclient import TestClient

_PRIVATE_ERROR = r"native diagnostic for C:\private\_swigfaiss.pyd"
_UNAVAILABLE = "Vector search backend is unavailable."


def test_main_import_and_openapi_never_attempt_faiss() -> None:
    script = """
import sys
from importlib.abc import MetaPathFinder

sys.path.insert(0, sys.argv[1])
assert "faiss" not in sys.modules

class RejectFaiss(MetaPathFinder):
    attempts = []
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "faiss" or fullname.startswith("faiss."):
            self.attempts.append(fullname)
            raise ImportError("injected FAISS load failure")

blocker = RejectFaiss()
sys.meta_path.insert(0, blocker)
from app.core.config import Settings
Settings.model_config["env_file"] = None
from app.main import app
from app.rag import FaissVectorStore
FaissVectorStore(".")
routes = app.openapi()["paths"]
assert "/api/v1/inventory/resources" in routes
assert "/api/v1/documents/index/status" in routes
assert "/api/v1/documents/search" in routes
assert "/api/v1/documents/index/rebuild" in routes
assert "/api/v1/assistant/ask" in routes
assert not blocker.attempts, blocker.attempts
assert "faiss" not in sys.modules
"""
    backend = Path(__file__).resolve().parents[2] / "backend"
    result = subprocess.run(
        [sys.executable, "-IB", "-X", "faulthandler", "-c", script, str(backend)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture
def failed_import(monkeypatch):
    real_import = builtins.__import__
    attempts = []

    def import_with_failure(name, *args, **kwargs):
        if name == "faiss":
            attempts.append(name)
            raise ImportError(_PRIVATE_ERROR)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_with_failure)
    return attempts


@pytest.fixture
def http_app(monkeypatch, tmp_path):
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    from app.main import create_app

    app = create_app()
    db = Mock()
    user = SimpleNamespace(id=uuid4())
    settings = Settings(
        _env_file=None, rag_index_dir=str(tmp_path / "vectors"), ollama_embed_dim=2
    )
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_csrf] = lambda: None
    monkeypatch.setattr(
        documents.AuthService,
        "get_user_roles_and_permissions",
        lambda *args, **kwargs: (
            [],
            {PERM_DOCUMENTS_MANAGE, PERM_DOCUMENTS_READ, PERM_INVENTORY_READ, PERM_REPORTS_READ},
        ),
    )
    with TestClient(app) as client:
        yield client, app, db, Path(settings.rag_index_dir)


def test_inventory_remains_available(http_app, failed_import, monkeypatch) -> None:
    client, _, db, _ = http_app
    from app.api import inventory

    list_resources = Mock(return_value=([], 0))
    monkeypatch.setattr(inventory.ResourceService, "list_resources", list_resources)
    response = client.get("/api/v1/inventory/resources")
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}
    db.commit.assert_called_once()
    list_resources.assert_called_once()
    assert failed_import == []


def test_status_and_search_distinguish_missing_index_from_unavailable_faiss(
    http_app, failed_import, monkeypatch, caplog
) -> None:
    client, app, db, index_dir = http_app
    response = client.get("/api/v1/documents/index/status")
    assert response.status_code == 200
    assert response.json()["ready"] is False
    assert response.json()["error"] == "Vector index is not initialized."
    assert failed_import == []

    # Existing pair triggers a real native-load attempt before opening the binary.
    index_dir.mkdir()
    (index_dir / "index.faiss").touch()
    FaissVectorStore(index_dir).manifest_path.write_text("{}", encoding="utf-8")
    response = client.get("/api/v1/documents/index/status")
    assert response.status_code == 200
    assert response.json()["ready"] is False
    assert response.json()["error"] == _UNAVAILABLE
    assert len(failed_import) == 1

    embedder = Mock()
    embedder.embed_texts.return_value = np.array([[1.0, 0.0]], dtype=np.float32)
    app.dependency_overrides[documents.get_embedding_client] = lambda: embedder
    monkeypatch.setattr(
        documents.DocumentIndexService,
        "_load_active_current_versions",
        lambda db: [
            (
                SimpleNamespace(id=uuid4()),
                SimpleNamespace(version_number=1, status="completed"),
            )
        ],
    )
    search = client.post("/api/v1/documents/search", json={"query": "Find a document"})
    assert search.status_code == 503
    assert search.json() == {"detail": _UNAVAILABLE}
    assert len(failed_import) == 2
    db.rollback.assert_called_once()
    assert _PRIVATE_ERROR in caplog.text
    assert _PRIVATE_ERROR not in response.text + search.text

    embedder.check_model_available.return_value = True
    embedder.expected_dim = 2
    embedder.model = "test"
    monkeypatch.setattr(
        documents.DocumentIndexService, "_load_active_current_versions", lambda db: []
    )
    before = {file.name: file.read_bytes() for file in index_dir.iterdir()}
    rebuild = client.post("/api/v1/documents/index/rebuild")
    assert rebuild.status_code == 503
    assert rebuild.json() == {"detail": _UNAVAILABLE}
    assert len(failed_import) == 3
    assert db.rollback.call_count == 2
    assert {file.name: file.read_bytes() for file in index_dir.iterdir()} == before


def test_operational_assistant_does_not_attempt_faiss(
    http_app, failed_import, monkeypatch
) -> None:
    client, app, db, _ = http_app
    question = "How many requests are waiting for approval?"
    router = Mock()
    router.route_question.return_value = AssistantRoutePlan(
        route="operational_intelligence"
    )
    app.dependency_overrides[assistant.get_assistant_router_client] = lambda: router
    op_result = IntelligenceAskResponse(
        question=question,
        status="answered",
        operation="requests_summary",
        explanation="Two requests are pending.",
        data={"pending_approval_count": 2},
        generated_at=datetime.now(UTC),
        model="test-operational",
    )
    ask = Mock(return_value=op_result)
    monkeypatch.setattr(
        "app.services.assistant.OperationalIntelligenceQAService.ask", ask
    )
    response = client.post("/api/v1/assistant/ask", json={"question": question})
    assert response.status_code == 200
    assert response.json()["source"] == "operational_intelligence"
    assert response.json()["data"] == {"pending_approval_count": 2}
    ask.assert_called_once()
    db.commit.assert_called_once()
    assert failed_import == []


def test_later_operation_can_load_real_faiss_after_failure(
    tmp_path, monkeypatch
) -> None:
    store = FaissVectorStore(tmp_path / "index", expected_dim=2)
    vectors = np.array([[1.0, 0.0]], dtype=np.float32)
    entry = ManifestEntry("chunk", "a" * 64, "example", [{"document_id": "d1", "version_number": 1}])
    with monkeypatch.context() as attempt:
        real_import = builtins.__import__

        def fail_once(name, *args, **kwargs):
            if name == "faiss":
                raise ImportError(_PRIVATE_ERROR)
            return real_import(name, *args, **kwargs)

        attempt.setattr(builtins, "__import__", fail_once)
        with pytest.raises(VectorStoreError, match=_UNAVAILABLE):
            store.save_atomic(vectors=vectors, entries=[entry], model="test")
    assert not store.index_dir.exists()

    status = store.save_atomic(vectors=vectors, entries=[entry], model="test")
    assert status.ready
    assert store.get_status().build_id == status.build_id
    assert store.search(vectors[0])[0]["text"] == "example"
