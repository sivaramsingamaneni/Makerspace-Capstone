"""Bounded, thread-safe in-memory sliding-window login rate limiter."""

import threading
import time
from collections import deque


class LoginRateLimiter:
    """Per-key sliding-window rate limiter for single-process MVP deployments.

    Bounded by ``max_keys`` to prevent unbounded memory growth under abuse.
    """

    def __init__(self, *, max_keys: int = 10_000) -> None:
        self._lock = threading.Lock()
        self._max_keys = max_keys
        self._attempts: dict[str, deque[float]] = {}

    def _prune_locked(self, key: str, cutoff: float) -> deque[float]:
        bucket = self._attempts.get(key)
        if bucket is None:
            return deque()
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            self._attempts.pop(key, None)
            return deque()
        return bucket

    def _evict_if_full_locked(self, cutoff: float) -> None:
        if len(self._attempts) < self._max_keys:
            return
        # First drop expired entries
        stale = [k for k, v in self._attempts.items() if not v or v[-1] <= cutoff]
        for k in stale:
            self._attempts.pop(k, None)
        # If still at capacity, drop oldest inserted key
        if len(self._attempts) >= self._max_keys:
            oldest_key = next(iter(self._attempts))
            self._attempts.pop(oldest_key, None)

    def is_limited(self, key: str, *, max_attempts: int, window_seconds: int) -> bool:
        """Return True if ``key`` has reached ``max_attempts`` within ``window_seconds``."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._prune_locked(key, cutoff)
            return len(bucket) >= max_attempts

    def record_failure(self, key: str, *, window_seconds: int) -> None:
        """Record a failed login attempt for ``key``."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._prune_locked(key, cutoff)
            if key not in self._attempts:
                self._evict_if_full_locked(cutoff)
            bucket.append(now)
            self._attempts[key] = bucket

    def clear_key(self, key: str) -> None:
        """Clear recorded failures for ``key`` after a successful login."""
        with self._lock:
            self._attempts.pop(key, None)

    def reset(self) -> None:
        """Clear all rate-limit state (intended for tests)."""
        with self._lock:
            self._attempts.clear()


login_rate_limiter = LoginRateLimiter()
