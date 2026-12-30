"""FAISS IndexFlatIP persistence with immutable build files & atomic pointer (Phase 9.8, M1)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    import faiss

POINTER_FILENAME = "current.json"
_WRITE_LOCK = threading.Lock()
logger = logging.getLogger(__name__)


class VectorStoreError(Exception):
    """Raised when the vector store or its native backend is unavailable."""


def _load_faiss() -> ModuleType:
    # Python serializes imports and caches successful loads. A failed load is
    # surfaced for this operation and may be attempted again by a later request.
    try:
        import faiss
    except ImportError as exc:
        logger.warning("FAISS initialization failed.", exc_info=True)
        raise VectorStoreError("Vector search backend is unavailable.") from exc
    return faiss


@dataclass(frozen=True)
class ManifestEntry:
    chunk_id: str
    text_sha256: str
    text: str
    sources: list[dict[str, Any]]


@dataclass(frozen=True)
class IndexStatus:
    ready: bool
    build_id: str | None = None
    model: str | None = None
    dimension: int | None = None
    chunk_count: int = 0
    built_at: str | None = None
    error: str | None = None


def _safe_child_filename(raw: Any, label: str) -> str:
    if not isinstance(raw, str) or not raw or Path(raw).name != raw or raw in (".", ".."):
        raise VectorStoreError(f"Pointer contains invalid {label} filename.")
    return raw


class FaissVectorStore:
    """Manages immutable ``index.<build_id>.faiss`` + ``manifest.<build_id>.json`` pairs.

    Publishes a single atomic ``current.json`` pointer only after both immutable
    files are written and fully verified. Preserves the previous valid index if
    a rebuild fails at any step.
    """

    def __init__(self, index_dir: str | Path, *, expected_dim: int = 768) -> None:
        self.index_dir = Path(index_dir).resolve()
        self.expected_dim = expected_dim
        self.pointer_path = self.index_dir / POINTER_FILENAME
        self._legacy_index_path = self.index_dir / "index.faiss"
        self._legacy_manifest_path = self.index_dir / "manifest.json"

    @property
    def index_path(self) -> Path:
        """Active index file path (resolves ``current.json`` if present, else legacy)."""
        if self.pointer_path.exists():
            try:
                ptr = json.loads(self.pointer_path.read_text(encoding="utf-8"))
                name = _safe_child_filename(ptr.get("index_file"), "index")
                return self.index_dir / name
            except Exception:
                return self.pointer_path
        return self._legacy_index_path

    @property
    def manifest_path(self) -> Path:
        """Active manifest file path (resolves ``current.json`` if present, else legacy)."""
        if self.pointer_path.exists():
            try:
                ptr = json.loads(self.pointer_path.read_text(encoding="utf-8"))
                name = _safe_child_filename(ptr.get("manifest_file"), "manifest")
                return self.index_dir / name
            except Exception:
                return self.pointer_path
        return self._legacy_manifest_path

    def _verify_pair(
        self,
        *,
        index_file: Path,
        manifest_file: Path,
        expected_build_id: str | None = None,
        expected_chunk_count: int | None = None,
        expected_model: str | None = None,
        runtime: ModuleType | None = None,
    ) -> tuple[faiss.Index, dict[str, Any]]:
        if not index_file.exists() or not manifest_file.exists():
            raise VectorStoreError("Vector index is not initialized.")
        if runtime is None:
            runtime = _load_faiss()
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            index = runtime.read_index(str(index_file))
        except Exception as exc:
            raise VectorStoreError("Vector index or manifest could not be loaded.") from exc

        if not isinstance(manifest, dict):
            raise VectorStoreError("Manifest payload must be a JSON object.")

        entries = manifest.get("entries")
        if not isinstance(entries, list):
            raise VectorStoreError("Manifest entries are invalid.")

        manifest_build_id = manifest.get("build_id")
        if expected_build_id is not None and manifest_build_id != expected_build_id:
            raise VectorStoreError("Vector index pointer and manifest build_id mismatch.")

        if index.d != self.expected_dim or manifest.get("dimension") != self.expected_dim:
            raise VectorStoreError("Vector index dimension mismatch.")

        if index.ntotal != len(entries) or manifest.get("chunk_count") != len(entries):
            raise VectorStoreError("Vector index and manifest chunk counts do not match.")

        if expected_chunk_count is not None and len(entries) != expected_chunk_count:
            raise VectorStoreError("Vector index pointer and manifest chunk counts do not match.")

        if expected_model is not None and manifest.get("model") != expected_model:
            raise VectorStoreError("Vector index pointer and manifest model mismatch.")

        expected_digest = hashlib.sha256(
            json.dumps(entries, sort_keys=True).encode("utf-8")
        ).hexdigest()
        if manifest.get("entries_sha256") != expected_digest:
            raise VectorStoreError("Manifest integrity checksum mismatch.")

        return index, manifest

    def _cleanup_old_files(self, *, keep_index_name: str, keep_manifest_name: str) -> None:
        """Best-effort remove abandoned temp files and superseded immutable build files."""
        keep = {POINTER_FILENAME, keep_index_name, keep_manifest_name}
        for child in self.index_dir.iterdir():
            if not child.is_file() or child.name in keep:
                continue
            is_tmp = child.name.endswith(".tmp")
            is_old_idx = child.name.startswith("index.") and child.name.endswith(".faiss")
            is_old_man = child.name.startswith("manifest.") and child.name.endswith(".json")
            if is_tmp or is_old_idx or is_old_man:
                try:
                    child.unlink(missing_ok=True)
                except OSError:
                    # Windows readers may still hold a handle; safe to retry on next build.
                    continue

    def save_atomic(
        self,
        *,
        vectors: np.ndarray,
        entries: list[ManifestEntry],
        model: str,
    ) -> IndexStatus:
        """Write immutable build files, verify them, then atomically swap ``current.json``."""
        if vectors.ndim != 2 or vectors.shape[1] != self.expected_dim:
            raise VectorStoreError(
                f"Expected vector matrix shape (N, {self.expected_dim}), got {vectors.shape}."
            )
        if vectors.shape[0] != len(entries):
            raise VectorStoreError("Vector count does not match manifest entry count.")

        runtime = _load_faiss()
        with _WRITE_LOCK:
            self.index_dir.mkdir(parents=True, exist_ok=True)
            index = runtime.IndexFlatIP(self.expected_dim)
            if vectors.shape[0] > 0:
                index.add(np.ascontiguousarray(vectors, dtype=np.float32))

            build_id = str(uuid.uuid4())
            built_at = datetime.now(UTC).isoformat()
            serialized_entries = [asdict(e) for e in entries]
            entries_digest = hashlib.sha256(
                json.dumps(serialized_entries, sort_keys=True).encode("utf-8")
            ).hexdigest()

            index_name = f"index.{build_id}.faiss"
            manifest_name = f"manifest.{build_id}.json"
            index_file = self.index_dir / index_name
            manifest_file = self.index_dir / manifest_name

            tmp_index = self.index_dir / f".{index_name}.tmp"
            tmp_manifest = self.index_dir / f".{manifest_name}.tmp"
            tmp_pointer = self.index_dir / f".current.{build_id}.tmp"

            manifest = {
                "build_id": build_id,
                "model": model,
                "dimension": self.expected_dim,
                "chunk_count": len(entries),
                "built_at": built_at,
                "entries_sha256": entries_digest,
                "entries": serialized_entries,
            }
            pointer = {
                "build_id": build_id,
                "index_file": index_name,
                "manifest_file": manifest_name,
                "model": model,
                "dimension": self.expected_dim,
                "chunk_count": len(entries),
                "built_at": built_at,
            }

            try:
                runtime.write_index(index, str(tmp_index))
                tmp_manifest.write_text(json.dumps(manifest), encoding="utf-8")
                os.replace(tmp_index, index_file)
                os.replace(tmp_manifest, manifest_file)

                # Verify the newly persisted immutable pair BEFORE publishing pointer.
                self._verify_pair(
                    index_file=index_file,
                    manifest_file=manifest_file,
                    expected_build_id=build_id,
                    expected_chunk_count=len(entries),
                    expected_model=model,
                    runtime=runtime,
                )

                tmp_pointer.write_text(json.dumps(pointer), encoding="utf-8")
                os.replace(tmp_pointer, self.pointer_path)
            except Exception:
                for p in (tmp_index, tmp_manifest, tmp_pointer, index_file, manifest_file):
                    try:
                        if p.exists():
                            p.unlink(missing_ok=True)
                    except OSError:
                        pass
                raise

            self._cleanup_old_files(
                keep_index_name=index_name,
                keep_manifest_name=manifest_name,
            )

        return IndexStatus(
            ready=True,
            build_id=build_id,
            model=model,
            dimension=self.expected_dim,
            chunk_count=len(entries),
            built_at=built_at,
        )

    def _load_verified(self) -> tuple[faiss.Index, dict[str, Any]]:
        if self.pointer_path.exists():
            try:
                pointer = json.loads(self.pointer_path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise VectorStoreError("Vector index pointer could not be loaded.") from exc

            if not isinstance(pointer, dict):
                raise VectorStoreError("Vector index pointer is invalid.")

            build_id = pointer.get("build_id")
            if not isinstance(build_id, str) or not build_id.strip():
                raise VectorStoreError("Vector index pointer is missing build_id.")

            index_name = _safe_child_filename(pointer.get("index_file"), "index")
            manifest_name = _safe_child_filename(pointer.get("manifest_file"), "manifest")
            if pointer.get("dimension") != self.expected_dim:
                raise VectorStoreError("Vector index pointer dimension mismatch.")

            chunk_count = pointer.get("chunk_count")
            if not isinstance(chunk_count, int) or chunk_count < 0:
                raise VectorStoreError("Vector index pointer chunk_count is invalid.")

            model = pointer.get("model")
            if model is not None and not isinstance(model, str):
                raise VectorStoreError("Vector index pointer model is invalid.")

            return self._verify_pair(
                index_file=self.index_dir / index_name,
                manifest_file=self.index_dir / manifest_name,
                expected_build_id=build_id,
                expected_chunk_count=chunk_count,
                expected_model=model,
            )

        # Legacy single-pair fallback only when current.json has never been created.
        return self._verify_pair(
            index_file=self._legacy_index_path,
            manifest_file=self._legacy_manifest_path,
        )

    def get_status(self) -> IndexStatus:
        try:
            _index, manifest = self._load_verified()
            return IndexStatus(
                ready=True,
                build_id=str(manifest.get("build_id")),
                model=str(manifest.get("model")),
                dimension=int(manifest.get("dimension")),
                chunk_count=int(manifest.get("chunk_count")),
                built_at=str(manifest.get("built_at")),
            )
        except VectorStoreError as exc:
            return IndexStatus(ready=False, error=str(exc))

    def search(
        self,
        query_vector: np.ndarray,
        *,
        top_k: int = 5,
        allowed_doc_versions: dict[str, int] | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        """Cosine-similarity search filtered strictly to authorized active current versions."""
        index, manifest = self._load_verified()
        if index.ntotal == 0:
            return []

        q = np.ascontiguousarray(query_vector.reshape(1, -1), dtype=np.float32)
        if q.shape[1] != self.expected_dim:
            raise VectorStoreError("Query vector dimension mismatch.")

        # Over-fetch to allow safe filtering against active/current documents
        fetch_k = min(index.ntotal, max(top_k * 5, 25))
        scores, indices = index.search(q, fetch_k)
        entries = manifest["entries"]

        results: list[dict[str, Any]] = []
        for score, idx in zip(scores[0], indices[0], strict=True):
            if idx < 0 or idx >= len(entries):
                continue
            entry = entries[idx]
            filtered_sources = []
            for src in entry["sources"]:
                doc_id = src["document_id"]
                ver_num = src["version_number"]
                if allowed_doc_versions is not None and allowed_doc_versions.get(doc_id) != ver_num:
                    continue
                if category is not None and src.get("category") != category:
                    continue
                filtered_sources.append(src)
            if not filtered_sources:
                continue
            results.append(
                {
                    "chunk_id": entry["chunk_id"],
                    "score": float(score),
                    "text": entry["text"],
                    "sources": filtered_sources,
                }
            )
            if len(results) >= top_k:
                break
        return results
