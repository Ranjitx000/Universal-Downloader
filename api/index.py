"""Backward-compatible entrypoint exposing `api_bp` for legacy imports."""

from downloader.config import Settings
from downloader.rate_limit import RateLimitRule, SlidingWindowRateLimiter
from downloader.routes import create_api_blueprint
from downloader.service import MediaService

_settings = Settings.from_env(start_reaper=False)
_service = MediaService(_settings)
_rate_limiter = SlidingWindowRateLimiter(
    {
        "info": RateLimitRule(_settings.info_rate_limit, _settings.info_rate_window_seconds),
        "download": RateLimitRule(
            _settings.download_rate_limit, _settings.download_rate_window_seconds
        ),
        "status": RateLimitRule(
            _settings.status_rate_limit, _settings.status_rate_window_seconds
        ),
    }
)

api_bp = create_api_blueprint(_service, _settings, _rate_limiter)

__all__ = ["api_bp"]
