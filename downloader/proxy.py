"""Outbound reverse-proxy & IP rotation pool for yt-dlp, HTTP requests, and headless browser."""

from __future__ import annotations

import logging
import random
import threading
import time
from typing import Any, Callable, Iterable, TypeVar
from urllib.parse import urlparse

from .config import Settings

logger = logging.getLogger(__name__)

T = TypeVar("T")

ALLOWED_PROXY_SCHEMES = frozenset({"http", "https", "socks4", "socks4a", "socks5", "socks5h"})
VALID_STRATEGIES = frozenset({"round_robin", "random", "failover"})


def normalize_proxy_url(raw: str) -> str | None:
    """Validate and normalize a proxy URL; return None if invalid."""
    candidate = (raw or "").strip()
    if not candidate:
        return None
    if "://" not in candidate:
        candidate = f"http://{candidate}"
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return None
    if parsed.scheme.lower() not in ALLOWED_PROXY_SCHEMES:
        return None
    if not parsed.hostname:
        return None
    return candidate


def redact_proxy_url(proxy_url: str | None) -> str:
    """Return a credential-free representation of a proxy URL for safe logging."""
    if not proxy_url:
        return "direct"
    try:
        parsed = urlparse(proxy_url)
    except ValueError:
        return "<invalid-proxy>"
    host = parsed.hostname or ""
    if parsed.port:
        host = f"{host}:{parsed.port}"
    if parsed.username or parsed.password:
        return f"{parsed.scheme}://***@{host}"
    return f"{parsed.scheme}://{host}"


def to_requests_proxies(proxy_url: str | None) -> dict[str, str] | None:
    """Convert a proxy URL into a `requests` proxies dict."""
    if not proxy_url:
        return None
    return {"http": proxy_url, "https": proxy_url}


def to_playwright_proxy(proxy_url: str | None) -> dict[str, str] | None:
    """Convert a proxy URL into Playwright's proxy configuration dict."""
    if not proxy_url:
        return None
    parsed = urlparse(proxy_url)
    if not parsed.hostname:
        return None
    server = f"{parsed.scheme}://{parsed.hostname}"
    if parsed.port:
        server = f"{server}:{parsed.port}"
    cfg: dict[str, str] = {"server": server}
    if parsed.username:
        cfg["username"] = parsed.username
    if parsed.password:
        cfg["password"] = parsed.password
    return cfg


def is_retryable_network_error(exc: Exception) -> bool:
    """Return True when an error suggests IP rate-limiting, geo/bot block, or proxy failure."""
    msg = str(exc).lower()
    markers = (
        "403",
        "429",
        "502",
        "503",
        "too many requests",
        "rate limit",
        "forbidden",
        "proxy",
        "tunnel",
        "timed out",
        "timeout",
        "connection reset",
        "connection refused",
        "connection aborted",
        "sign in to confirm you're not a bot",
        "confirm you’re not a bot",
        "not a bot",
        "captcha",
        "cloudflare",
        "blocked",
    )
    return any(marker in msg for marker in markers)


def is_bot_challenge_error(exc: Exception) -> bool:
    """Return True when an error indicates bot protection or JS/cookie challenge."""
    msg = str(exc).lower()
    markers = (
        "403",
        "429",
        "sign in to confirm you're not a bot",
        "confirm you’re not a bot",
        "not a bot",
        "captcha",
        "cloudflare",
        "forbidden",
        "challenge",
        "cookies",
    )
    return any(marker in msg for marker in markers)


class ProxyPool:
    """Thread-safe rotating proxy pool with per-proxy failure cooldowns."""

    def __init__(
        self,
        proxies: Iterable[str] = (),
        *,
        strategy: str = "round_robin",
        cooldown_seconds: int = 60,
    ) -> None:
        normalized: list[str] = []
        seen: set[str] = set()
        for raw in proxies:
            norm = normalize_proxy_url(raw)
            if norm and norm not in seen:
                seen.add(norm)
                normalized.append(norm)

        self._proxies: tuple[str, ...] = tuple(normalized)
        self._strategy = strategy if strategy in VALID_STRATEGIES else "round_robin"
        self._cooldown_seconds = max(0, int(cooldown_seconds))
        self._lock = threading.Lock()
        self._index = 0
        self._cooldowns: dict[str, float] = {}

    @classmethod
    def from_settings(cls, settings: Settings) -> "ProxyPool":
        return cls(
            settings.outbound_proxies,
            strategy=settings.proxy_rotation_strategy,
            cooldown_seconds=settings.proxy_cooldown_seconds,
        )

    @property
    def has_proxies(self) -> bool:
        return bool(self._proxies)

    def __len__(self) -> int:
        return len(self._proxies)

    def acquire(self, *, exclude: set[str] | None = None) -> str | None:
        """Select the next healthy proxy URL, or None if no proxies are configured."""
        if not self._proxies:
            return None

        now = time.monotonic()
        excluded = exclude or set()

        with self._lock:
            candidates = [p for p in self._proxies if p not in excluded]
            if not candidates:
                candidates = list(self._proxies)

            healthy = [p for p in candidates if self._cooldowns.get(p, 0.0) <= now]
            pool = healthy if healthy else sorted(
                candidates, key=lambda p: self._cooldowns.get(p, 0.0)
            )

            if self._strategy == "random":
                return random.choice(pool)
            if self._strategy == "failover":
                return pool[0]

            # round_robin across healthy proxies
            total = len(self._proxies)
            for _ in range(total):
                pick = self._proxies[self._index % total]
                self._index = (self._index + 1) % total
                if pick in pool:
                    return pick
            return pool[0]

    def mark_failed(self, proxy_url: str | None) -> None:
        """Place a proxy on temporary cooldown after a failure."""
        if not proxy_url or self._cooldown_seconds <= 0:
            return
        with self._lock:
            if proxy_url in self._proxies:
                self._cooldowns[proxy_url] = time.monotonic() + self._cooldown_seconds
                logger.warning(
                    "Proxy %s placed on %ds cooldown",
                    redact_proxy_url(proxy_url),
                    self._cooldown_seconds,
                )

    def mark_success(self, proxy_url: str | None) -> None:
        """Clear any active cooldown for a proxy that succeeded."""
        if not proxy_url:
            return
        with self._lock:
            self._cooldowns.pop(proxy_url, None)

    def status_summary(self) -> dict[str, Any]:
        """Return a credential-safe status snapshot for health/diagnostics."""
        now = time.monotonic()
        with self._lock:
            cooling = sum(1 for exp in self._cooldowns.values() if exp > now)
            return {
                "configured": len(self._proxies),
                "healthy": max(0, len(self._proxies) - cooling),
                "cooling_down": cooling,
                "strategy": self._strategy,
                "endpoints": [redact_proxy_url(p) for p in self._proxies],
            }


def run_with_proxy_failover(
    pool: ProxyPool | None,
    fn: Callable[[str | None], T],
    *,
    max_retries: int = 2,
) -> T:
    """Execute `fn(proxy_url)` with automatic rotation to a different IP on retryable errors."""
    if pool is None or not pool.has_proxies:
        return fn(None)

    attempts = 1 + min(max(0, max_retries), max(0, len(pool) - 1))
    tried: set[str] = set()
    last_exc: Exception | None = None

    for attempt in range(attempts):
        proxy_url = pool.acquire(exclude=tried)
        if proxy_url:
            tried.add(proxy_url)
        try:
            result = fn(proxy_url)
            pool.mark_success(proxy_url)
            return result
        except Exception as exc:
            last_exc = exc
            pool.mark_failed(proxy_url)
            if attempt + 1 >= attempts or not is_retryable_network_error(exc):
                raise
            logger.info(
                "Retrying request with rotated proxy IP (attempt %d/%d) after: %s",
                attempt + 2,
                attempts,
                exc,
            )

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Proxy failover exhausted without result.")
