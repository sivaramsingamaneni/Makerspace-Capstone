"""Strict server-side upload validation for PDF, DOCX, and TXT files (Phase 9.1)."""

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import PureWindowsPath

from app.services.errors import ValidationError

ALLOWED_EXTENSIONS: dict[str, str] = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".txt": "txt",
}
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 50 MiB zip-bomb guard
_MAX_DOCX_ENTRIES = 500
_EXECUTABLE_PREFIXES = (b"MZ", b"\x7fELF", b"#!/", b"#! ")


@dataclass(frozen=True)
class ValidatedUpload:
    original_filename: str
    file_format: str
    size_bytes: int
    content_sha256: str


def sanitize_original_filename(raw_name: str | None) -> str:
    """Strip paths and control chars; never trust client filenames as filesystem paths."""
    if not raw_name or not raw_name.strip():
        raise ValidationError("Filename is required.")
    # Reject explicit traversal markers or separators before extracting basename
    if ".." in raw_name or "/" in raw_name or "\\" in raw_name:
        base = PureWindowsPath(raw_name.replace("/", "\\")).name
        if not base or base in (".", ".."):
            raise ValidationError("Invalid filename.")
    else:
        base = raw_name
    cleaned = _CONTROL_CHARS_RE.sub("", base).strip()
    if not cleaned or cleaned in (".", ".."):
        raise ValidationError("Invalid filename.")
    if len(cleaned) > 255:
        stem, dot, ext = cleaned.rpartition(".")
        cleaned = f"{stem[: 254 - len(ext)]}.{ext}" if dot and len(ext) <= 10 else cleaned[:255]
    return cleaned


def _validate_pdf_bytes(data: bytes) -> None:
    if not data.startswith(b"%PDF-"):
        raise ValidationError("Uploaded file content does not match a valid PDF document.")


def _validate_docx_bytes(data: bytes) -> None:
    if not data.startswith(b"PK\x03\x04"):
        raise ValidationError("Uploaded file content does not match a valid DOCX document.")
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_DOCX_ENTRIES:
                raise ValidationError("DOCX archive contains too many entries.")
            total_uncompressed = 0
            names: set[str] = set()
            for info in infos:
                if ".." in info.filename or info.filename.startswith(("/", "\\")):
                    raise ValidationError("DOCX archive contains unsafe entry paths.")
                total_uncompressed += info.file_size
                if total_uncompressed > _MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise ValidationError("DOCX uncompressed content exceeds safety limit.")
                names.add(info.filename)
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise ValidationError("Uploaded archive is not a valid DOCX document.")
    except zipfile.BadZipFile as exc:
        raise ValidationError("Uploaded DOCX file is malformed or corrupted.") from exc


def _validate_txt_bytes(data: bytes) -> None:
    if b"\x00" in data:
        raise ValidationError("Text file cannot contain binary null bytes.")
    if data.startswith(_EXECUTABLE_PREFIXES):
        raise ValidationError("Executable or script files are not allowed.")
    try:
        decoded = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationError("Text file must be valid UTF-8.") from exc
    if not decoded.strip():
        raise ValidationError("Text file contains no readable text.")


def validate_document_upload(
    *,
    raw_filename: str | None,
    data: bytes,
    max_upload_bytes: int,
) -> ValidatedUpload:
    """Validate filename, extension, size, magic bytes, and content safety."""
    safe_name = sanitize_original_filename(raw_filename)
    suffix = PureWindowsPath(safe_name).suffix.lower()
    file_format = ALLOWED_EXTENSIONS.get(suffix)
    if file_format is None:
        raise ValidationError("Only PDF (.pdf), DOCX (.docx), and TXT (.txt) files are allowed.")

    size_bytes = len(data)
    if size_bytes <= 0:
        raise ValidationError("Uploaded file is empty.")
    if size_bytes > max_upload_bytes:
        raise ValidationError(
            f"Uploaded file exceeds maximum allowed size of {max_upload_bytes} bytes."
        )

    if file_format == "pdf":
        _validate_pdf_bytes(data)
    elif file_format == "docx":
        _validate_docx_bytes(data)
    else:
        _validate_txt_bytes(data)

    digest = hashlib.sha256(data).hexdigest()
    return ValidatedUpload(
        original_filename=safe_name,
        file_format=file_format,
        size_bytes=size_bytes,
        content_sha256=digest,
    )
