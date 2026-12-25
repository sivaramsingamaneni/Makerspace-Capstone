"""Safe text extraction for PDF, DOCX, and TXT preserving page/section markers."""

import io
from dataclasses import dataclass

from docx import Document as DocxDocument
from pypdf import PdfReader


class ExtractionError(Exception):
    """Raised on extraction failure carrying only a safe machine-readable code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ExtractionResult:
    text: str
    page_count: int | None


def _extract_pdf(data: bytes) -> ExtractionResult:
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise ExtractionError("PDF_ENCRYPTED")
        pages: list[str] = []
        for idx, page in enumerate(reader.pages, start=1):
            content = (page.extract_text() or "").strip()
            if content:
                pages.append(f"[Page {idx}]\n{content}")
        combined = "\n\n".join(pages).strip()
        if not combined:
            raise ExtractionError("EMPTY_EXTRACTED_TEXT")
        return ExtractionResult(text=combined, page_count=len(reader.pages))
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError("PDF_PARSE_ERROR") from exc


def _extract_docx(data: bytes) -> ExtractionResult:
    try:
        doc = DocxDocument(io.BytesIO(data))
        blocks: list[str] = []
        for para in doc.paragraphs:
            text = para.text.strip()
            if not text:
                continue
            style_name = (para.style.name or "").lower() if para.style is not None else ""
            if "heading" in style_name:
                blocks.append(f"[Section: {text}]")
            else:
                blocks.append(text)
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    blocks.append(" | ".join(cells))
        combined = "\n\n".join(blocks).strip()
        if not combined:
            raise ExtractionError("EMPTY_EXTRACTED_TEXT")
        return ExtractionResult(text=combined, page_count=None)
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError("DOCX_PARSE_ERROR") from exc


def _extract_txt(data: bytes) -> ExtractionResult:
    try:
        decoded = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n").strip()
    except UnicodeDecodeError as exc:
        raise ExtractionError("TXT_DECODE_ERROR") from exc
    if not decoded:
        raise ExtractionError("EMPTY_EXTRACTED_TEXT")
    return ExtractionResult(text=decoded, page_count=1)


def extract_document_text(file_format: str, data: bytes) -> ExtractionResult:
    """Extract normalized text with page/section markers from validated document bytes."""
    if file_format == "pdf":
        return _extract_pdf(data)
    if file_format == "docx":
        return _extract_docx(data)
    if file_format == "txt":
        return _extract_txt(data)
    raise ExtractionError("UNSUPPORTED_FORMAT")
