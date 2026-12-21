"""Shared pytest fixtures for backend unit and API tests."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app import create_app
from downloader.config import Settings
from downloader.rate_limit import RateLimitRule, SlidingWindowRateLimiter
from downloader.service import MediaService


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        download_dir=(tmp_path / "downloads").resolve(),
        static_dir=(Path(__file__).resolve().parent.parent / "public"),
        max_clip_duration_seconds=300,
        max_full_download_seconds=1800,
        max_pending_jobs=5,
        max_jobs_stored=50,
        job_ttl_seconds=120,
        file_ttl_seconds=60,
        allow_unsafe_local_dns=True,
        start_reaper=False,
        rate_limit_enabled=True,
        info_rate_limit=5,
        info_rate_window_seconds=60,
        download_rate_limit=3,
        download_rate_window_seconds=60,
        status_rate_limit=50,
        status_rate_window_seconds=60,
        enable_debug_endpoints=False,
    )


@pytest.fixture()
def service(test_settings: Settings) -> MediaService:
    svc = MediaService(test_settings)
    yield svc
    svc.executor.shutdown(wait=False)
    svc.preview_executor.shutdown(wait=False)


@pytest.fixture()
def client(test_settings: Settings, service: MediaService):
    limiter = SlidingWindowRateLimiter(
        {
            "info": RateLimitRule(test_settings.info_rate_limit, test_settings.info_rate_window_seconds),
            "download": RateLimitRule(
                test_settings.download_rate_limit, test_settings.download_rate_window_seconds
            ),
            "status": RateLimitRule(
                test_settings.status_rate_limit, test_settings.status_rate_window_seconds
            ),
        }
    )
    app = create_app(test_settings, service=service, rate_limiter=limiter)
    app.config["TESTING"] = True
    with app.test_client() as test_client:
        yield test_client


@pytest.fixture()
def fake_ytdlp_factory():
    """Return helper that builds a mock context-managed YoutubeDL returning fake info."""

    def _build(info: dict, on_download=None):
        instance = MagicMock()

        def _extract(url, download=False):
            if download and on_download is not None:
                on_download(url, instance)
            return info

        instance.extract_info.side_effect = _extract
        instance.__enter__.return_value = instance
        instance.__exit__.return_value = False
        return lambda opts: instance

    return _build
