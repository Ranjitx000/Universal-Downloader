"""Background daemon reaper for expired jobs and orphaned temporary media files."""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable

from .job_store import ACTIVE_STATUSES, JobStore
from .media import is_path_within

logger = logging.getLogger(__name__)


def _safe_unlink(path: Path, base_dir: Path) -> bool:
    if not is_path_within(path, base_dir):
        logger.warning("Refusing to remove path outside download directory: %s", path)
        return False
    try:
        if path.is_file():
            path.unlink()
            return True
    except OSError as exc:
        logger.warning("Failed to remove expired file %s: %s", path.name, exc)
    return False


class CleanupReaper:
    """Periodically evicts expired jobs and removes orphaned files on disk."""

    def __init__(
        self,
        *,
        job_store: JobStore,
        download_dir: Path,
        file_ttl_seconds: int,
        interval_seconds: int = 60,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._job_store = job_store
        self._download_dir = Path(download_dir).resolve()
        self._file_ttl_seconds = file_ttl_seconds
        self._interval_seconds = interval_seconds
        self._clock = clock or time.time
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="media-reaper", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def run_once(self, *, now: float | None = None) -> tuple[int, int]:
        """Run one cleanup sweep. Returns (evicted_jobs_count, deleted_files_count)."""
        ts = self._clock() if now is None else now
        evicted_jobs = self._job_store.evict_expired(now=ts)
        deleted_files = 0

        for job in evicted_jobs:
            filename = job.get("filename")
            if filename and _safe_unlink(Path(filename), self._download_dir):
                deleted_files += 1

        if not self._download_dir.exists():
            return len(evicted_jobs), deleted_files

        referenced = {
            str(Path(p).resolve())
            for p in self._job_store.referenced_filenames()
        }
        active_ids = self._job_store.active_ids()

        for entry in os.scandir(self._download_dir):
            if not entry.is_file():
                continue
            if any(entry.name.startswith(active_id) for active_id in active_ids):
                continue
            entry_path = Path(entry.path).resolve()
            if str(entry_path) in referenced:
                continue
            try:
                stat = entry.stat()
            except OSError:
                continue
            age = ts - stat.st_mtime
            if age >= self._file_ttl_seconds:
                if _safe_unlink(entry_path, self._download_dir):
                    deleted_files += 1

        if evicted_jobs or deleted_files:
            logger.info("Reaper cleaned %d expired job(s) and %d file(s)", len(evicted_jobs), deleted_files)
        return len(evicted_jobs), deleted_files

    def _run(self) -> None:
        while not self._stop_event.wait(self._interval_seconds):
            try:
                self.run_once()
            except Exception as exc:
                logger.exception("Unexpected error in cleanup reaper: %s", exc)
