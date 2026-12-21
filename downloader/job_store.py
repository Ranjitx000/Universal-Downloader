"""Thread-safe in-memory job store with TTL eviction and capacity guards."""

from __future__ import annotations

import copy
import threading
import time
from typing import Any, Callable

ACTIVE_STATUSES: frozenset[str] = frozenset({
    "pending",
    "resolving_metadata",
    "downloading",
    "tracking",
    "trimming",
    "analyzing",
    "fixing",
})
TERMINAL_STATUSES: frozenset[str] = frozenset({"completed", "error"})


class JobStoreCapacityError(RuntimeError):
    """Raised when pending/active job queue exceeds configured backpressure limit."""


class JobStore:
    """Thread-safe store returning deep-copied snapshots to prevent race conditions."""

    def __init__(
        self,
        *,
        ttl_seconds: int = 1800,
        file_ttl_seconds: int = 900,
        max_jobs: int = 500,
        max_pending_jobs: int = 12,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._file_ttl_seconds = file_ttl_seconds
        self._max_jobs = max_jobs
        self._max_pending_jobs = max_pending_jobs
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}

    def create(self, job_id: str, initial_data: dict[str, Any]) -> dict[str, Any]:
        """Insert a new job, enforcing queue backpressure and max capacity."""
        now = self._clock()
        with self._lock:
            self.evict_expired(now=now)
            active_count = sum(
                1 for job in self._jobs.values() if job.get("status") in ACTIVE_STATUSES
            )
            if active_count >= self._max_pending_jobs:
                raise JobStoreCapacityError(
                    "Server is busy processing other requests. Please try again shortly."
                )

            if len(self._jobs) >= self._max_jobs:
                self._evict_oldest_terminal()
            if len(self._jobs) >= self._max_jobs:
                raise JobStoreCapacityError("Job store is temporarily full. Please try again shortly.")

            record = copy.deepcopy(initial_data)
            record["job_id"] = job_id
            record.setdefault("status", "pending")
            record.setdefault("progress", 0)
            record["created_at"] = now
            record["updated_at"] = now
            record.setdefault("expires_at", None)
            self._jobs[job_id] = record
            return copy.deepcopy(record)

    def get(self, job_id: str) -> dict[str, Any] | None:
        """Return a snapshot of a job, or None if missing/expired."""
        now = self._clock()
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return None
            if self._is_record_expired(record, now):
                self._jobs.pop(job_id, None)
                return None
            return copy.deepcopy(record)

    def update(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        """Atomically update fields on a job record and return the updated snapshot."""
        now = self._clock()
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return None
            record.update(copy.deepcopy(fields))
            record["updated_at"] = now
            if record.get("status") == "completed" and record.get("expires_at") is None:
                record["expires_at"] = now + self._file_ttl_seconds
            elif record.get("status") == "error" and record.get("expires_at") is None:
                record["expires_at"] = now + self._ttl_seconds
            return copy.deepcopy(record)

    def delete(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._jobs.pop(job_id, None)

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.get("status") in ACTIVE_STATUSES)

    def queue_position(self, job_id: str) -> int:
        """Return 1-based queue position for pending jobs, or 0 if running/terminal."""
        with self._lock:
            target = self._jobs.get(job_id)
            if not target or target.get("status") != "pending":
                return 0
            target_ts = target.get("created_at", 0.0)
            ahead = sum(
                1
                for j in self._jobs.values()
                if j.get("status") == "pending" and j.get("created_at", 0.0) < target_ts
            )
            return ahead + 1

    def total_count(self) -> int:
        with self._lock:
            return len(self._jobs)

    def active_ids(self) -> set[str]:
        """Return job IDs currently in any active (non-terminal) state."""
        with self._lock:
            return {
                job_id
                for job_id, record in self._jobs.items()
                if record.get("status") in ACTIVE_STATUSES
            }

    def referenced_filenames(self) -> set[str]:
        """Return filenames currently referenced by non-expired jobs."""
        with self._lock:
            paths: set[str] = set()
            for record in self._jobs.values():
                filename = record.get("filename")
                if filename:
                    paths.add(filename)
            return paths

    def evict_expired(self, *, now: float | None = None) -> list[dict[str, Any]]:
        """Remove expired jobs and return their records so callers can delete files."""
        ts = self._clock() if now is None else now
        evicted: list[dict[str, Any]] = []
        with self._lock:
            to_delete = [
                job_id
                for job_id, record in self._jobs.items()
                if self._is_record_expired(record, ts)
            ]
            for job_id in to_delete:
                evicted.append(self._jobs.pop(job_id))
        return evicted

    def _is_record_expired(self, record: dict[str, Any], now: float) -> bool:
        status = record.get("status")
        if status in ACTIVE_STATUSES:
            # Guard against permanently stuck jobs (2x TTL)
            return (now - record.get("updated_at", now)) > (self._ttl_seconds * 2)
        expires_at = record.get("expires_at")
        if expires_at is not None and now >= expires_at:
            return True
        return (now - record.get("updated_at", now)) >= self._ttl_seconds

    def _evict_oldest_terminal(self) -> None:
        terminal = [
            (record.get("updated_at", 0.0), job_id)
            for job_id, record in self._jobs.items()
            if record.get("status") in TERMINAL_STATUSES
        ]
        if not terminal:
            return
        terminal.sort()
        self._jobs.pop(terminal[0][1], None)
