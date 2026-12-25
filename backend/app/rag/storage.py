"""Pluggable document storage backend with strict path-traversal guards (Phase 9.1)."""

import re
import uuid
from pathlib import Path
from typing import Protocol

from app.services.errors import ValidationError

_STORAGE_KEY_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.(pdf|docx|txt)$"
)


def make_storage_key(document_id: uuid.UUID, version_id: uuid.UUID, file_format: str) -> str:
    """Generate a server-controlled relative storage key (never uses user filenames)."""
    fmt = file_format.lower().strip()
    if fmt not in ("pdf", "docx", "txt"):
        raise ValidationError(f"Unsupported file format: '{file_format}'.")
    key = f"{document_id}/{version_id}.{fmt}"
    if not _STORAGE_KEY_RE.match(key):
        raise ValidationError("Invalid generated storage key.")
    return key


class DocumentStorageBackend(Protocol):
    """Abstract storage interface so local disk can later be swapped for S3/object storage."""

    def save_bytes(self, storage_key: str, data: bytes) -> None: ...
    def read_bytes(self, storage_key: str) -> bytes: ...
    def delete_key(self, storage_key: str) -> bool: ...


class LocalDocumentStorage:
    """Stores raw uploaded documents inside a configured, git-ignored local directory."""

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir).resolve()

    def _resolve_safe_path(self, storage_key: str) -> Path:
        if not _STORAGE_KEY_RE.match(storage_key):
            raise ValidationError("Invalid storage key.")
        target = (self.base_dir / storage_key).resolve()
        if not target.is_relative_to(self.base_dir):
            raise ValidationError("Storage path escapes configured root directory.")
        return target

    def save_bytes(self, storage_key: str, data: bytes) -> None:
        target = self._resolve_safe_path(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def read_bytes(self, storage_key: str) -> bytes:
        target = self._resolve_safe_path(storage_key)
        return target.read_bytes()

    def delete_key(self, storage_key: str) -> bool:
        target = self._resolve_safe_path(storage_key)
        if not target.exists():
            return False
        target.unlink()
        # Best-effort remove empty document folder
        parent = target.parent
        if parent != self.base_dir and parent.exists() and not any(parent.iterdir()):
            parent.rmdir()
        return True
