"""Tests for the background disk and job cleanup reaper."""

from __future__ import annotations

import os
from pathlib import Path

from downloader.job_store import JobStore
from downloader.reaper import CleanupReaper


def test_reaper_removes_expired_jobs_and_orphans_while_preserving_active(tmp_path: Path):
    dl = tmp_path / "downloads"
    dl.mkdir()
    now = [2000.0]

    expired_file = dl / "expired.mp4"
    expired_file.write_bytes(b"old")

    orphan_file = dl / "orphan.part"
    orphan_file.write_bytes(b"stale")
    os.utime(orphan_file, (1800.0, 1800.0))

    active_file = dl / "active-id_src.webm"
    active_file.write_bytes(b"in-progress")
    os.utime(active_file, (1800.0, 1800.0))

    fresh_file = dl / "fresh.mp4"
    fresh_file.write_bytes(b"recent")
    os.utime(fresh_file, (2090.0, 2090.0))

    store = JobStore(ttl_seconds=120, file_ttl_seconds=60, clock=lambda: now[0])
    store.create("expired-id", {"status": "pending"})
    store.update("expired-id", status="completed", filename=str(expired_file))
    store.create("active-id", {"status": "downloading"})

    now[0] = 2100.0
    reaper = CleanupReaper(
        job_store=store,
        download_dir=dl,
        file_ttl_seconds=60,
        clock=lambda: now[0],
    )
    evicted_jobs, deleted_files = reaper.run_once(now=now[0])

    assert evicted_jobs == 1
    assert deleted_files == 2
    assert not expired_file.exists()
    assert not orphan_file.exists()
    assert active_file.exists()
    assert fresh_file.exists()
