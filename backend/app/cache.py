"""Tiny in-memory TTL + LRU cache (per process). Enough for a single-instance demo deployment."""

import os
import time
from collections import OrderedDict
from typing import Callable, Generic, Hashable, Optional, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


def env_seconds(name: str, default: float) -> float:
    """Non-negative float from the environment; malformed values fall back to `default` instead of crashing."""
    try:
        value = float(os.getenv(name, "").strip() or default)
    except ValueError:
        return default
    return value if value >= 0 else default


class TTLCache(Generic[K, V]):
    def __init__(self, maxsize: int, ttl_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.maxsize = maxsize
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._items: OrderedDict[K, tuple[float, float, V]] = OrderedDict()  # key -> (expires_at, stored_at, value)

    def get(self, key: K) -> Optional[V]:
        hit = self.get_with_age(key)
        return hit[0] if hit else None

    def get_with_age(self, key: K) -> Optional[tuple[V, float]]:
        """Return (value, age_seconds) or None if missing/expired."""
        item = self._items.get(key)
        if item is None:
            return None
        expires_at, stored_at, value = item
        now = self._clock()
        if now >= expires_at:
            del self._items[key]
            return None
        self._items.move_to_end(key)
        return value, now - stored_at

    def set(self, key: K, value: V) -> None:
        if self.ttl_seconds <= 0 or self.maxsize <= 0:
            return
        now = self._clock()
        self._items[key] = (now + self.ttl_seconds, now, value)
        self._items.move_to_end(key)
        while len(self._items) > self.maxsize:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)
