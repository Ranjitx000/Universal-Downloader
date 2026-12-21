"""Thread-safe bounded TTL cache with singleflight request coalescing."""

from __future__ import annotations

import copy
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, TypeVar

T = TypeVar("T")


class TTLCache:
    """Bounded LRU + TTL cache returning deep-copied snapshots for thread safety."""

    def __init__(
        self,
        *,
        ttl_seconds: int = 900,
        max_entries: int = 256,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ttl_seconds = max(1, ttl_seconds)
        self._max_entries = max(1, max_entries)
        self._clock = clock or time.monotonic
        self._lock = threading.RLock()
        self._items: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Any | None:
        now = self._clock()
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if now >= expires_at:
                self._items.pop(key, None)
                return None
            self._items.move_to_end(key)
            return copy.deepcopy(value)

    def set(self, key: str, value: Any, *, ttl_seconds: int | None = None) -> None:
        now = self._clock()
        ttl = self._ttl_seconds if ttl_seconds is None else max(1, ttl_seconds)
        with self._lock:
            self._evict_expired(now)
            self._items[key] = (now + ttl, copy.deepcopy(value))
            self._items.move_to_end(key)
            while len(self._items) > self._max_entries:
                self._items.popitem(last=False)

    def delete(self, key: str) -> None:
        with self._lock:
            self._items.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        with self._lock:
            self._evict_expired(self._clock())
            return len(self._items)

    def _evict_expired(self, now: float) -> None:
        stale = [k for k, (exp, _) in self._items.items() if now >= exp]
        for key in stale:
            self._items.pop(key, None)


class _Flight:
    __slots__ = ("done", "result", "error")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.result: Any = None
        self.error: BaseException | None = None


class Singleflight:
    """Coalesce concurrent calls for the same key so only one caller executes `fn`."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._flights: dict[str, _Flight] = {}

    def do(self, key: str, fn: Callable[[], T]) -> T:
        with self._lock:
            flight = self._flights.get(key)
            is_leader = flight is None
            if is_leader:
                flight = _Flight()
                self._flights[key] = flight

        if not is_leader:
            flight.done.wait()
            if flight.error is not None:
                raise flight.error
            return copy.deepcopy(flight.result)

        try:
            value = fn()
            flight.result = value
            return copy.deepcopy(value)
        except BaseException as exc:
            flight.error = exc
            raise
        finally:
            with self._lock:
                self._flights.pop(key, None)
                flight.done.set()
