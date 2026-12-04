"""A tiny thread-safe TTL cache used to keep CMC API credit usage low.

CoinMarketCap bills per call (``credit_count`` in every response), and an
LLM agent may ask for the same quotes several times inside one reasoning
loop.  Caching identical GET requests for a short, per-endpoint TTL keeps
answers fresh while avoiding duplicate charges.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable


class TTLCache:
    """In-memory cache where each entry expires after its own TTL."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._store: dict[str, tuple[float, Any]] = {}
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Any | None:
        """Return the cached value, or ``None`` when missing/expired."""
        now = self._clock()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self.misses += 1
                return None
            expires_at, value = entry
            if now >= expires_at:
                del self._store[key]
                self.misses += 1
                return None
            self.hits += 1
            return value

    def set(self, key: str, value: Any, ttl_seconds: float) -> None:
        with self._lock:
            self._store[key] = (self._clock() + ttl_seconds, value)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)
