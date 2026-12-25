"""Process-wide bounded concurrency guard for local Ollama inference (Phase 9.8, M3).

Single-worker MVP guard protecting the local GPU (RTX 4050 6 GB / 16 GB RAM)
from simultaneous Ollama embedding, routing, and generation calls.

Sequential multi-stage requests (e.g. ``assistant_router`` -> ``embedder`` ->
``generator``) acquire and release the permit **per Ollama HTTP call**, so they
never deadlock on ``max_concurrent=1``.
"""

import threading
from collections.abc import Generator
from contextlib import contextmanager


class OllamaBusyError(Exception):
    """Raised when the bounded Ollama concurrency queue times out."""


class OllamaConcurrencyGuard:
    """Thread-safe bounded semaphore with explicit wait timeout."""

    def __init__(
        self,
        *,
        max_concurrent: int = 1,
        wait_timeout_seconds: float = 30.0,
    ) -> None:
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be >= 1.")
        if wait_timeout_seconds < 0:
            raise ValueError("wait_timeout_seconds must be >= 0.")
        self._max_concurrent = max_concurrent
        self._wait_timeout_seconds = wait_timeout_seconds
        self._semaphore = threading.BoundedSemaphore(max_concurrent)

    @property
    def max_concurrent(self) -> int:
        return self._max_concurrent

    @property
    def wait_timeout_seconds(self) -> float:
        return self._wait_timeout_seconds

    @contextmanager
    def acquire(
        self,
        *,
        timeout_seconds: float | None = None,
    ) -> Generator[None, None, None]:
        """Acquire one Ollama inference slot or raise ``OllamaBusyError`` on timeout."""
        wait = self._wait_timeout_seconds if timeout_seconds is None else timeout_seconds
        acquired = self._semaphore.acquire(timeout=wait)
        if not acquired:
            raise OllamaBusyError(
                "Local AI service is busy handling another request. Please retry shortly."
            )
        try:
            yield
        finally:
            self._semaphore.release()


# Single shared process-wide guard reused by embedding, generation, and routing clients.
_default_guard = OllamaConcurrencyGuard(max_concurrent=1, wait_timeout_seconds=30.0)


def get_ollama_guard() -> OllamaConcurrencyGuard:
    """Return the shared process-wide ``OllamaConcurrencyGuard``."""
    return _default_guard
