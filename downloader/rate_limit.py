"""Thread-safe sliding-window per-IP rate limiter."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class RateLimitRule:
    limit: int
    window_seconds: int


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int = 0


class SlidingWindowRateLimiter:
    """In-memory thread-safe sliding window rate limiter keyed by (bucket, client_ip)."""

    def __init__(
        self,
        rules: dict[str, RateLimitRule],
        *,
        clock: Callable[[], float] | None = None,
        prune_interval_seconds: float = 60.0,
    ) -> None:
        self._rules = dict(rules)
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._hits: dict[tuple[str, str], deque[float]] = {}
        self._prune_interval = prune_interval_seconds
        self._last_prune = self._clock()

    def check(self, bucket: str, client_ip: str) -> RateLimitResult:
        """Record a hit for (bucket, client_ip) if allowed, else return retry delay."""
        rule = self._rules.get(bucket)
        if rule is None:
            return RateLimitResult(allowed=True, limit=0, remaining=0)

        now = self._clock()
        cutoff = now - rule.window_seconds
        key = (bucket, client_ip or "unknown")

        with self._lock:
            self._maybe_prune(now)
            dq = self._hits.get(key)
            if dq is None:
                dq = deque()
                self._hits[key] = dq

            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= rule.limit:
                retry_after = max(1, math.ceil((dq[0] + rule.window_seconds) - now))
                return RateLimitResult(
                    allowed=False,
                    limit=rule.limit,
                    remaining=0,
                    retry_after_seconds=retry_after,
                )

            dq.append(now)
            remaining = max(0, rule.limit - len(dq))
            return RateLimitResult(allowed=True, limit=rule.limit, remaining=remaining)

    def _maybe_prune(self, now: float) -> None:
        if now - self._last_prune < self._prune_interval:
            return
        self._last_prune = now
        stale_keys: list[tuple[str, str]] = []
        for key, dq in self._hits.items():
            rule = self._rules.get(key[0])
            if not rule:
                stale_keys.append(key)
                continue
            cutoff = now - rule.window_seconds
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if not dq:
                stale_keys.append(key)
        for key in stale_keys:
            self._hits.pop(key, None)
