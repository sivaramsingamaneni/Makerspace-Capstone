"""End-to-end PostgreSQL tests for Phase 9.1 RAG document ingestion APIs.

Authenticated strictly as ``makerspace_v2_test_runtime``.
"""

import io
from collections.abc import Generator
from pathlib import Path

import pytest
from app.api.documents import get_document_storage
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
from app.rag.storage import LocalDocumentStorage
from conftest import make_unique_suffix
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import Engine, create_engine, delete, select, text
from sqlalchemy.orm import Session, sessionmaker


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


def _make_client(rt_engine: Engine, storage_dir: Path) -> TestClient:
    app = create_app()
    session_factory = sessionmaker(bind=rt_engine, autoflush=False, expire_on_commit=False)
    dev_settings = Settings(_env_file=None, environment="development", rag_storage_dir=str(storage_dir))

    def _override_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: dev_settings
    app.dependency_overrides[get_document_storage] = lambda: LocalDocumentStorage(storage_dir)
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


def _docx_bytes(heading: str, body: str) -> bytes:
    d = DocxDocument()
    d.add_heading(heading, level=1)
    d.add_paragraph(body)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _blank_pdf_bytes() -> bytes:
    w = PdfWriter()
    w.add_blank_page(width=100, height=100)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def test_rag_document_ingestion_lifecycle_and_security(
    rt_engine: Engine,
    pg_engine: Engine,
    tmp_path: Path,
) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    storage_dir = tmp_path / "rag_docs"

    user_ids: list = []
    role_ids: list = []
    created_perm_ids: list = []
    doc_ids: list = []

    try:
        with Session(rt_engine) as setup:
            admin = User(
                email=f"doc-admin-{suffix}@example.com",
                full_name="Doc Admin",
                password_hash=hash_password(password),
                is_active=True,
            )
            student = User(
                email=f"doc-student-{suffix}@example.com",
                full_name="Doc Student",
                password_hash=hash_password(password),
                is_active=True,
            )
            reader = User(
                email=f"doc-reader-{suffix}@example.com",
                full_name="Doc Reader",
                password_hash=hash_password(password),
                is_active=True,
            )
            admin_role = Role(name=f"doc_admin_{suffix}")
            reader_role = Role(name=f"doc_reader_{suffix}")
            setup.add_all([admin, student, reader, admin_role, reader_role])
            setup.flush()

            perm_map: dict[str, Permission] = {}
            for code in DOCUMENT_PERMISSIONS:
                p = setup.execute(
                    select(Permission).where(Permission.code == code)
                ).scalar_one_or_none()
                if p is None:
                    p = Permission(code=code)
                    setup.add(p)
                    setup.flush()
                    created_perm_ids.append(p.id)
                perm_map[code] = p
                setup.add(RolePermission(role_id=admin_role.id, permission_id=p.id))
            setup.add(
                RolePermission(role_id=reader_role.id, permission_id=perm_map[PERM_DOCUMENTS_READ].id)
            )
            setup.add(UserRole(user_id=admin.id, role_id=admin_role.id))
            setup.add(UserRole(user_id=reader.id, role_id=reader_role.id))
            setup.commit()
            admin_id, student_id, reader_id = admin.id, student.id, reader.id
            user_ids = [admin_id, student_id, reader_id]
            role_ids = [admin_role.id, reader_role.id]

        admin_client = _make_client(rt_engine, storage_dir)
        admin_headers = _login(admin_client, f"doc-admin-{suffix}@example.com", password)

        student_client = _make_client(rt_engine, storage_dir)
        student_headers = _login(student_client, f"doc-student-{suffix}@example.com", password)

        reader_client = _make_client(rt_engine, storage_dir)
        _login(reader_client, f"doc-reader-{suffix}@example.com", password)

        # 1. Unauthorized student blocked from upload and listing
        assert (
            student_client.post(
                "/api/v1/documents",
                data={"title": "Blocked", "category": "sop"},
                files={"file": ("a.txt", b"hello world", "text/plain")},
                headers=student_headers,
            ).status_code
            == 403
        )
        assert student_client.get("/api/v1/documents").status_code == 403

        # 2. CSRF required on upload
        assert (
            admin_client.post(
                "/api/v1/documents",
                data={"title": "No CSRF", "category": "sop"},
                files={"file": ("a.txt", b"hello world", "text/plain")},
                headers={"Origin": "http://localhost:5173"},
            ).status_code
            == 403
        )

        # 3. Upload TXT with path-traversal filename -> sanitized, stored outside git, no path leaked
        r_txt = admin_client.post(
            "/api/v1/documents",
            data={"title": "3D Printer SOP", "category": "sop"},
            files={"file": ("../../evil/printer_v1.txt", b"Step 1: Calibrate bed.", "text/plain")},
            headers=admin_headers,
        )
        assert r_txt.status_code == 201, r_txt.text
        doc_id = r_txt.json()["document"]["id"]
        doc_ids.append(doc_id)
        assert r_txt.json()["version"]["original_filename"] == "printer_v1.txt"
        assert r_txt.json()["version"]["status"] == "completed"
        assert "storage_key" not in r_txt.text
        assert str(storage_dir) not in r_txt.text

        # 4. Duplicate file content upload as new version -> 409
        assert (
            admin_client.post(
                f"/api/v1/documents/{doc_id}/versions",
                files={"file": ("dup.txt", b"Step 1: Calibrate bed.", "text/plain")},
                headers=admin_headers,
            ).status_code
            == 409
        )

        # 5. Upload DOCX v2 -> preserves v1, extracts section markers
        docx_data = _docx_bytes("Safety", "Always wear safety glasses.")
        r_v2 = admin_client.post(
            f"/api/v1/documents/{doc_id}/versions",
            files={
                "file": (
                    "printer_v2.docx",
                    docx_data,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            headers=admin_headers,
        )
        assert r_v2.status_code == 201, r_v2.text
        assert r_v2.json()["version"]["version_number"] == 2
        assert r_v2.json()["version"]["status"] == "completed"

        r_detail = admin_client.get(f"/api/v1/documents/{doc_id}")
        assert r_detail.status_code == 200
        assert len(r_detail.json()["versions"]) == 2

        r_v2_text = admin_client.get(f"/api/v1/documents/{doc_id}/versions/2")
        assert r_v2_text.status_code == 200
        assert "[Section: Safety]" in r_v2_text.json()["extracted_text"]

        # 6. Blank PDF uploads cleanly with status='failed' and safe error code only
        r_pdf = admin_client.post(
            "/api/v1/documents",
            data={"title": "Empty PDF", "category": "manual"},
            files={"file": ("empty.pdf", _blank_pdf_bytes(), "application/pdf")},
            headers=admin_headers,
        )
        assert r_pdf.status_code == 201
        pdf_doc_id = r_pdf.json()["document"]["id"]
        doc_ids.append(pdf_doc_id)
        assert r_pdf.json()["version"]["status"] == "failed"
        assert r_pdf.json()["version"]["extraction_error_code"] == "EMPTY_EXTRACTED_TEXT"

        # 7. Invalid / executable file rejected and HTTP 413 oversized upload rejected
        assert (
            admin_client.post(
                "/api/v1/documents",
                data={"title": "Bad", "category": "sop"},
                files={"file": ("bad.exe", b"MZ\x90\x00", "application/octet-stream")},
                headers=admin_headers,
            ).status_code
            == 422
        )
        big_settings = Settings(
            _env_file=None,
            environment="development",
            rag_storage_dir=str(storage_dir),
            rag_max_upload_bytes=16,
        )
        admin_client.app.dependency_overrides[get_settings] = lambda: big_settings  # type: ignore[attr-defined]
        assert (
            admin_client.post(
                "/api/v1/documents",
                data={"title": "Too Big", "category": "sop"},
                files={"file": ("big.txt", b"x" * 32, "text/plain")},
                headers=admin_headers,
            ).status_code
            == 413
        )
        dev_settings = Settings(
            _env_file=None, environment="development", rag_storage_dir=str(storage_dir)
        )
        admin_client.app.dependency_overrides[get_settings] = lambda: dev_settings  # type: ignore[attr-defined]

        # 8. Soft-delete removes binary files post-commit and blocks reader access (H1, M2)
        r_del = admin_client.delete(
            f"/api/v1/documents/{doc_id}",
            headers=admin_headers,
        )
        assert r_del.status_code == 200
        assert r_del.json()["document"]["is_active"] is False
        assert r_del.json()["removed_files"] == 2
        assert not (storage_dir / doc_id).exists()

        # Double delete -> 409; uploading new version to deleted doc -> 409
        assert admin_client.delete(f"/api/v1/documents/{doc_id}", headers=admin_headers).status_code == 409
        assert (
            admin_client.post(
                f"/api/v1/documents/{doc_id}/versions",
                files={"file": ("v3.txt", b"after delete", "text/plain")},
                headers=admin_headers,
            ).status_code
            == 409
        )

        # H1: soft-deleted doc and extracted_text return 404 for ordinary readers
        assert reader_client.get(f"/api/v1/documents/{doc_id}").status_code == 404
        assert reader_client.get(f"/api/v1/documents/{doc_id}/versions/1").status_code == 404
        assert reader_client.get(f"/api/v1/documents/{doc_id}/versions/2").status_code == 404
        assert admin_client.get(f"/api/v1/documents/{doc_id}").status_code == 404
        # M2: include_deleted=true requires documents.manage (403 for documents.read only)
        assert reader_client.get("/api/v1/documents?include_deleted=true").status_code == 403
        assert (
            reader_client.get(f"/api/v1/documents/{doc_id}?include_deleted=true").status_code == 403
        )
        assert (
            admin_client.get(f"/api/v1/documents/{doc_id}?include_deleted=true").status_code == 200
        )

        # M1: Filesystem delete failure after soft-delete commit keeps document inactive
        class _FailDeleteStorage(LocalDocumentStorage):
            def delete_key(self, storage_key: str) -> bool:
                raise OSError("simulated disk error")

        admin_client.app.dependency_overrides[get_document_storage] = (  # type: ignore[attr-defined]
            lambda: _FailDeleteStorage(storage_dir)
        )
        r_del_fail_fs = admin_client.delete(
            f"/api/v1/documents/{pdf_doc_id}",
            headers=admin_headers,
        )
        assert r_del_fail_fs.status_code == 200
        assert r_del_fail_fs.json()["document"]["is_active"] is False
        assert r_del_fail_fs.json()["removed_files"] == 0
        # Restore real storage and verify default list excludes both deleted documents
        assert admin_client.get("/api/v1/documents").json()["total"] == 0
    finally:
        with Session(pg_engine) as cleanup:
            if doc_ids:
                cleanup.execute(
                    delete(RagDocumentVersion).where(RagDocumentVersion.document_id.in_(doc_ids))
                )
                cleanup.execute(delete(RagDocument).where(RagDocument.id.in_(doc_ids)))
            if user_ids:
                cleanup.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
                cleanup.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
                cleanup.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            if role_ids:
                cleanup.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
                cleanup.execute(delete(Role).where(Role.id.in_(role_ids)))
            if created_perm_ids:
                cleanup.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            if user_ids:
                cleanup.execute(delete(User).where(User.id.in_(user_ids)))
            cleanup.commit()
