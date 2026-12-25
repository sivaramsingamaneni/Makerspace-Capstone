"""Focused unit tests for Phase 9.1 RAG validation, storage safety, and text extraction."""

import io
import uuid
import zipfile
from pathlib import Path

import pytest
from app.rag.extraction import ExtractionError, extract_document_text
from app.rag.storage import LocalDocumentStorage, make_storage_key
from app.rag.validation import sanitize_original_filename, validate_document_upload
from app.services.errors import ValidationError
from docx import Document as DocxDocument
from pypdf import PdfWriter


def _make_sample_docx_bytes() -> bytes:
    doc = DocxDocument()
    doc.add_heading("Laser Cutter SOP", level=1)
    doc.add_paragraph("Turn on the fume extractor before starting.")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_minimal_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_sanitize_filename_and_storage_key_prevent_path_traversal(tmp_path: Path) -> None:
    assert sanitize_original_filename("../../evil/manual.pdf") == "manual.pdf"
    assert sanitize_original_filename("C:\\Windows\\System32\\sop.txt") == "sop.txt"

    doc_id = uuid.uuid4()
    ver_id = uuid.uuid4()
    key = make_storage_key(doc_id, ver_id, "txt")
    storage = LocalDocumentStorage(tmp_path)
    storage.save_bytes(key, b"safe content")
    assert storage.read_bytes(key) == b"safe content"
    assert storage.delete_key(key) is True

    with pytest.raises(ValidationError):
        storage.save_bytes("../escape.txt", b"bad")
    with pytest.raises(ValidationError):
        storage.save_bytes("not-a-valid-key.exe", b"bad")


def test_validate_upload_rejects_executables_oversized_empty_and_bad_magic() -> None:
    with pytest.raises(ValidationError):
        validate_document_upload(raw_filename="run.exe", data=b"MZ123", max_upload_bytes=1024)
    with pytest.raises(ValidationError):
        validate_document_upload(raw_filename="script.txt", data=b"#!/bin/sh\nrm", max_upload_bytes=1024)
    with pytest.raises(ValidationError):
        validate_document_upload(raw_filename="empty.txt", data=b"", max_upload_bytes=1024)
    with pytest.raises(ValidationError):
        validate_document_upload(raw_filename="big.txt", data=b"a" * 20, max_upload_bytes=10)
    with pytest.raises(ValidationError):
        validate_document_upload(raw_filename="fake.pdf", data=b"not a pdf", max_upload_bytes=1024)
    with pytest.raises(ValidationError):
        validate_document_upload(raw_filename="bin.txt", data=b"hi\x00there", max_upload_bytes=1024)

    # Zip without DOCX structure rejected
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("hello.txt", "world")
    with pytest.raises(ValidationError):
        validate_document_upload(
            raw_filename="fake.docx",
            data=zbuf.getvalue(),
            max_upload_bytes=4096,
        )


def test_extract_txt_docx_and_empty_pdf() -> None:
    txt_res = extract_document_text("txt", b"Safety rule 1\r\nSafety rule 2")
    assert txt_res.page_count == 1
    assert "Safety rule 1\nSafety rule 2" in txt_res.text

    docx_bytes = _make_sample_docx_bytes()
    validated = validate_document_upload(
        raw_filename="sop.docx",
        data=docx_bytes,
        max_upload_bytes=1024 * 1024,
    )
    assert validated.file_format == "docx"
    docx_res = extract_document_text("docx", docx_bytes)
    assert "[Section: Laser Cutter SOP]" in docx_res.text
    assert "fume extractor" in docx_res.text

    # Blank valid PDF produces safe EMPTY_EXTRACTED_TEXT error code
    pdf_bytes = _make_minimal_pdf_bytes()
    with pytest.raises(ExtractionError) as exc_info:
        extract_document_text("pdf", pdf_bytes)
    assert exc_info.value.code == "EMPTY_EXTRACTED_TEXT"


def test_extract_encrypted_pdf_and_corrupted_files() -> None:
    """Phase 9.1.4: safe machine-readable error codes for encrypted/corrupt PDF and DOCX."""
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.encrypt("secret-pass")
    enc_buf = io.BytesIO()
    writer.write(enc_buf)
    with pytest.raises(ExtractionError) as enc_err:
        extract_document_text("pdf", enc_buf.getvalue())
    assert enc_err.value.code == "PDF_ENCRYPTED"

    with pytest.raises(ExtractionError) as bad_pdf_err:
        extract_document_text("pdf", b"%PDF-1.4\nnot-valid-pdf-structure")
    assert bad_pdf_err.value.code == "PDF_PARSE_ERROR"

    with pytest.raises(ExtractionError) as bad_docx_err:
        extract_document_text("docx", b"PK\x03\x04not-a-valid-docx")
    assert bad_docx_err.value.code == "DOCX_PARSE_ERROR"


def test_cleanup_helpers_handle_commit_and_storage_failures_safely(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """M1: cleanup logs safe recovery errors without leaking paths or masking DB errors."""
    from unittest.mock import MagicMock

    from app.api.documents import _cleanup_after_commit_failure
    from app.rag.service import DocumentIngestionService

    doc_id = uuid.uuid4()
    key = make_storage_key(doc_id, uuid.uuid4(), "txt")
    failing_storage = MagicMock()
    failing_storage.delete_key.side_effect = OSError(f"boom at {tmp_path}/secret")

    import logging

    doc_logger = logging.getLogger("app.api.documents")
    svc_logger = logging.getLogger("app.rag.service")
    doc_logger.disabled = False
    svc_logger.disabled = False

    with caplog.at_level("ERROR", logger="app.api.documents"):
        _cleanup_after_commit_failure(failing_storage, key, doc_id)
    assert str(doc_id) in caplog.text
    assert str(tmp_path) not in caplog.text

    caplog.clear()
    with caplog.at_level("ERROR", logger="app.rag.service"):
        removed = DocumentIngestionService.cleanup_storage_keys(
            failing_storage, [key], document_id=doc_id
        )
    assert removed == 0
    assert str(doc_id) in caplog.text
    assert str(tmp_path) not in caplog.text
