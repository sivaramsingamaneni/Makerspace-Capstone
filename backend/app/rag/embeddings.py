"""Local-only Ollama embedding client with strict dimension and finite-float checks."""

import math
from urllib.parse import urlparse

import httpx
import numpy as np

from app.core.ollama_guard import OllamaBusyError, get_ollama_guard

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class EmbeddingServiceError(Exception):
    """Raised when local Ollama embeddings are unavailable, timed out, or malformed."""


def _validate_local_ollama_url(base_url: str) -> str:
    parsed = urlparse(base_url.strip())
    if (
        parsed.scheme not in ("http", "https")
        or (parsed.hostname or "").lower() not in _LOCAL_HOSTS
    ):
        raise ValueError(
            "Ollama base URL must bind to localhost (127.0.0.1, localhost, or ::1)."
        )
    return base_url.strip().rstrip("/")


def normalize_vectors(raw_vectors: list[list[float]], *, expected_dim: int) -> np.ndarray:
    """Validate shape, finiteness, and non-zero norms, then L2-normalize to float32."""
    if not raw_vectors:
        return np.empty((0, expected_dim), dtype=np.float32)

    cleaned: list[list[float]] = []
    for idx, vec in enumerate(raw_vectors):
        if not isinstance(vec, list) or len(vec) != expected_dim:
            got = len(vec) if isinstance(vec, list) else "invalid"
            raise EmbeddingServiceError(
                f"Embedding vector {idx} has invalid dimension "
                f"(expected {expected_dim}, got {got})."
            )
        row: list[float] = []
        for val in vec:
            if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
                raise EmbeddingServiceError("Embedding response contains non-finite value.")
            row.append(float(val))
        cleaned.append(row)

    arr = np.asarray(cleaned, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    if np.any(norms <= 0.0):
        raise EmbeddingServiceError("Embedding response contains a zero-norm vector.")
    return arr / norms


class OllamaEmbeddingClient:
    """HTTP client calling local Ollama ``/api/tags`` and ``/api/embed`` via ``httpx``."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "nomic-embed-text",
        expected_dim: int = 768,
        timeout_seconds: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = _validate_local_ollama_url(base_url)
        self.model = model.strip()
        self.expected_dim = expected_dim
        self.timeout_seconds = timeout_seconds
        self._external_client = client

    def _get_client(self) -> tuple[httpx.Client, bool]:
        if self._external_client is not None:
            return self._external_client, False
        return httpx.Client(timeout=self.timeout_seconds), True

    def check_model_available(self) -> bool:
        """Return True if local Ollama responds and lists ``self.model``."""
        client, owns = self._get_client()
        try:
            resp = client.get(f"{self.base_url}/api/tags")
            if resp.status_code != 200:
                return False
            data = resp.json()
            models = data.get("models", [])
            if not isinstance(models, list):
                return False
            target = self.model
            for entry in models:
                if isinstance(entry, dict):
                    name = str(entry.get("name", ""))
                    if name == target or name.startswith(f"{target}:"):
                        return True
            return False
        except (httpx.HTTPError, ValueError):
            return False
        finally:
            if owns:
                client.close()

    def embed_texts(self, texts: list[str], *, batch_size: int = 16) -> np.ndarray:
        """Embed texts in bounded batches and return L2-normalized float32 matrix."""
        if not texts:
            return np.empty((0, self.expected_dim), dtype=np.float32)
        if batch_size <= 0:
            raise ValueError("batch_size must be positive.")

        client, owns = self._get_client()
        batches: list[np.ndarray] = []
        try:
            for start in range(0, len(texts), batch_size):
                batch = texts[start : start + batch_size]
                try:
                    with get_ollama_guard().acquire():
                        resp = client.post(
                            f"{self.base_url}/api/embed",
                            json={"model": self.model, "input": batch},
                        )
                except OllamaBusyError as exc:
                    raise EmbeddingServiceError(str(exc)) from exc
                except httpx.TimeoutException as exc:
                    raise EmbeddingServiceError(
                        "Local embedding service timed out."
                    ) from exc
                except httpx.HTTPError as exc:
                    raise EmbeddingServiceError(
                        "Local embedding service is unavailable."
                    ) from exc

                if resp.status_code == 404:
                    raise EmbeddingServiceError(
                        f"Embedding model '{self.model}' is not available in Ollama."
                    )
                if resp.status_code != 200:
                    raise EmbeddingServiceError(
                        f"Embedding service returned HTTP {resp.status_code}."
                    )

                try:
                    payload = resp.json()
                except ValueError as exc:
                    raise EmbeddingServiceError(
                        "Embedding service returned invalid JSON."
                    ) from exc

                raw_embeddings = payload.get("embeddings")
                if not isinstance(raw_embeddings, list) or len(raw_embeddings) != len(batch):
                    raise EmbeddingServiceError(
                        "Embedding response count does not match input batch size."
                    )
                batches.append(
                    normalize_vectors(raw_embeddings, expected_dim=self.expected_dim)
                )
        finally:
            if owns:
                client.close()

        return np.vstack(batches) if batches else np.empty((0, self.expected_dim), dtype=np.float32)
