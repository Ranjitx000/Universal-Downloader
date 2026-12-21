"""Tests for the thread-safe sliding-window rate limiter."""

from __future__ import annotations

import threading

from downloader.rate_limit import RateLimitRule, SlidingWindowRateLimiter


def test_sliding_window_blocks_and_recovers():
    now = [100.0]
    limiter = SlidingWindowRateLimiter(
        {"download": RateLimitRule(limit=2, window_seconds=10)},
        clock=lambda: now[0],
        prune_interval_seconds=1.0,
    )

    assert limiter.check("download", "1.2.3.4").allowed is True
    assert limiter.check("download", "1.2.3.4").remaining == 0

    blocked = limiter.check("download", "1.2.3.4")
    assert blocked.allowed is False
    assert blocked.retry_after_seconds == 10

    # Different IP has independent bucket
    assert limiter.check("download", "5.6.7.8").allowed is True

    # Advance past window
    now[0] = 111.0
    after = limiter.check("download", "1.2.3.4")
    assert after.allowed is True
    assert after.remaining == 1


def test_rate_limiter_thread_safety():
    limiter = SlidingWindowRateLimiter({"info": RateLimitRule(limit=10, window_seconds=60)})
    allowed_count = 0
    lock = threading.Lock()

    def _worker():
        nonlocal allowed_count
        if limiter.check("info", "10.0.0.1").allowed:
            with lock:
                allowed_count += 1

    threads = [threading.Thread(target=_worker) for _ in range(30)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert allowed_count == 10
