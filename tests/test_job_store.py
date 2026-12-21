"""Tests for the thread-safe JobStore."""

from __future__ import annotations

import threading

import pytest

from downloader.job_store import JobStore, JobStoreCapacityError


def test_job_store_snapshots_are_immutable():
    store = JobStore(ttl_seconds=60, file_ttl_seconds=30, max_jobs=10, max_pending_jobs=5)
    snap = store.create("j1", {"status": "pending", "title": "Original"})
    snap["title"] = "Mutated"
    assert store.get("j1")["title"] == "Original"


def test_job_store_active_count_and_backpressure():
    store = JobStore(ttl_seconds=60, file_ttl_seconds=30, max_jobs=10, max_pending_jobs=2)
    store.create("j1", {"status": "pending"})
    store.create("j2", {"status": "trimming"})
    assert store.active_count() == 2

    with pytest.raises(JobStoreCapacityError):
        store.create("j3", {"status": "pending"})

    # Moving j1 to completed frees capacity
    store.update("j1", status="completed")
    assert store.active_count() == 1
    store.create("j3", {"status": "resolving_metadata"})
    assert store.active_count() == 2


def test_job_store_ttl_eviction():
    now = [1000.0]
    store = JobStore(ttl_seconds=120, file_ttl_seconds=30, clock=lambda: now[0])
    store.create("j1", {"status": "pending"})
    store.update("j1", status="completed", filename="/tmp/j1.mp4")

    now[0] = 1029.0
    assert store.evict_expired() == []
    assert store.get("j1") is not None

    now[0] = 1031.0
    evicted = store.evict_expired()
    assert len(evicted) == 1
    assert evicted[0]["job_id"] == "j1"
    assert store.get("j1") is None


def test_job_store_concurrent_updates():
    store = JobStore(max_jobs=100, max_pending_jobs=50)
    store.create("shared", {"status": "downloading", "progress": 0})

    def _bump(val: int):
        store.update("shared", progress=val)

    threads = [threading.Thread(target=_bump, args=(i,)) for i in range(1, 51)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert 1 <= store.get("shared")["progress"] <= 50
