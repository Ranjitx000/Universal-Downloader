"""Configuration settings for the Universal Downloader & YouTube Cutter backend."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_int(name: str, default: int, *, minimum: int = 0) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, value)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_csv(name: str) -> tuple[str, ...]:
    raw = os.environ.get(name, "")
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _env_base_url(name: str) -> str:
    raw = os.environ.get(name, "").strip().rstrip("/")
    if not raw:
        return ""
    if raw.startswith(("https://", "http://")):
        return raw
    return ""


@dataclass(frozen=True)
class Settings:
    """Immutable application settings loaded from environment variables."""

    download_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("DOWNLOAD_DIR", Path.cwd() / "downloads")).resolve()
    )
    static_dir: Path = field(default_factory=lambda: Path(os.getcwd()) / "public")
    port: int = field(default_factory=lambda: _env_int("PORT", 8080, minimum=1))

    # Media & clip limits
    max_clip_duration_seconds: int = field(
        default_factory=lambda: _env_int("MAX_CLIP_DURATION_SECONDS", 600, minimum=1)
    )
    max_gif_duration_seconds: int = field(
        default_factory=lambda: _env_int("MAX_GIF_DURATION_SECONDS", 30, minimum=1)
    )
    max_full_download_seconds: int = field(
        default_factory=lambda: _env_int("MAX_FULL_DOWNLOAD_SECONDS", 3600, minimum=60)
    )
    max_preview_duration_seconds: int = field(
        default_factory=lambda: _env_int("MAX_PREVIEW_DURATION_SECONDS", 1200, minimum=60)
    )
    max_file_size_bytes: int = field(
        default_factory=lambda: _env_int("MAX_FILE_SIZE_MB", 500, minimum=10) * 1024 * 1024
    )
    yt_dlp_socket_timeout: int = field(
        default_factory=lambda: _env_int("YTDLP_SOCKET_TIMEOUT", 30, minimum=5)
    )
    ffmpeg_timeout_seconds: int = field(
        default_factory=lambda: _env_int("FFMPEG_TIMEOUT_SECONDS", 300, minimum=30)
    )
    ffprobe_timeout_seconds: int = field(
        default_factory=lambda: _env_int("FFPROBE_TIMEOUT_SECONDS", 15, minimum=5)
    )
    ffmpeg_threads: int = field(
        default_factory=lambda: _env_int("FFMPEG_THREADS", 2, minimum=0)
    )

    # Concurrency, caching, jobs, and retention
    max_workers: int = field(default_factory=lambda: _env_int("MAX_WORKERS", 3, minimum=1))
    max_preview_workers: int = field(
        default_factory=lambda: _env_int("MAX_PREVIEW_WORKERS", 2, minimum=1)
    )
    info_cache_ttl_seconds: int = field(
        default_factory=lambda: _env_int("INFO_CACHE_TTL_SECONDS", 900, minimum=30)
    )
    subtitle_cache_ttl_seconds: int = field(
        default_factory=lambda: _env_int("SUBTITLE_CACHE_TTL_SECONDS", 1800, minimum=30)
    )
    static_cache_max_age: int = field(
        default_factory=lambda: _env_int("STATIC_CACHE_MAX_AGE", 3600, minimum=0)
    )
    max_pending_jobs: int = field(default_factory=lambda: _env_int("MAX_PENDING_JOBS", 12, minimum=1))
    max_jobs_stored: int = field(default_factory=lambda: _env_int("MAX_JOBS_STORED", 500, minimum=20))
    job_ttl_seconds: int = field(default_factory=lambda: _env_int("JOB_TTL_SECONDS", 1800, minimum=60))
    file_ttl_seconds: int = field(default_factory=lambda: _env_int("FILE_TTL_SECONDS", 900, minimum=30))
    reaper_interval_seconds: int = field(
        default_factory=lambda: _env_int("REAPER_INTERVAL_SECONDS", 60, minimum=10)
    )
    delete_after_download: bool = field(
        default_factory=lambda: _env_bool("DELETE_AFTER_DOWNLOAD", False)
    )

    # Rate limiting (requests per window)
    rate_limit_enabled: bool = field(default_factory=lambda: _env_bool("RATE_LIMIT_ENABLED", True))
    info_rate_limit: int = field(default_factory=lambda: _env_int("INFO_RATE_LIMIT", 30, minimum=1))
    info_rate_window_seconds: int = field(
        default_factory=lambda: _env_int("INFO_RATE_WINDOW_SECONDS", 60, minimum=1)
    )
    download_rate_limit: int = field(
        default_factory=lambda: _env_int("DOWNLOAD_RATE_LIMIT", 10, minimum=1)
    )
    download_rate_window_seconds: int = field(
        default_factory=lambda: _env_int("DOWNLOAD_RATE_WINDOW_SECONDS", 60, minimum=1)
    )
    status_rate_limit: int = field(default_factory=lambda: _env_int("STATUS_RATE_LIMIT", 120, minimum=1))
    status_rate_window_seconds: int = field(
        default_factory=lambda: _env_int("STATUS_RATE_WINDOW_SECONDS", 60, minimum=1)
    )

    # Security & networking
    public_base_url: str = field(default_factory=lambda: _env_base_url("PUBLIC_BASE_URL"))
    cors_origins: tuple[str, ...] = field(default_factory=lambda: _env_csv("CORS_ORIGINS"))
    trust_proxy: bool = field(default_factory=lambda: _env_bool("TRUST_PROXY", False))
    enable_debug_endpoints: bool = field(
        default_factory=lambda: _env_bool("ENABLE_DEBUG_ENDPOINTS", False)
    )
    allow_unsafe_local_dns: bool = field(
        default_factory=lambda: _env_bool("ALLOW_UNSAFE_LOCAL_DNS", False)
    )
    spotify_max_bytes: int = field(
        default_factory=lambda: _env_int("SPOTIFY_MAX_BYTES", 2 * 1024 * 1024, minimum=65536)
    )
    start_reaper: bool = True

    # Outbound reverse-proxy / IP rotation & headless browser
    outbound_proxies: tuple[str, ...] = field(
        default_factory=lambda: (
            _env_csv("OUTBOUND_PROXIES")
            or _env_csv("PROXY_URLS")
            or (
                (os.environ.get("REVERSE_PROXY_URL", "").strip() or os.environ.get("PROXY_URL", "").strip(),)
                if (os.environ.get("REVERSE_PROXY_URL", "").strip() or os.environ.get("PROXY_URL", "").strip())
                else ()
            )
        )
    )
    proxy_rotation_strategy: str = field(
        default_factory=lambda: (os.environ.get("PROXY_ROTATION_STRATEGY", "round_robin").strip().lower() or "round_robin")
    )
    proxy_cooldown_seconds: int = field(
        default_factory=lambda: _env_int("PROXY_COOLDOWN_SECONDS", 60, minimum=0)
    )
    proxy_max_retries: int = field(
        default_factory=lambda: _env_int("PROXY_MAX_RETRIES", 2, minimum=0)
    )
    headless_browser_enabled: bool = field(
        default_factory=lambda: _env_bool("HEADLESS_BROWSER_ENABLED", True)
    )
    headless_browser_fallback_only: bool = field(
        default_factory=lambda: _env_bool("HEADLESS_BROWSER_FALLBACK_ONLY", True)
    )
    headless_browser_timeout_ms: int = field(
        default_factory=lambda: _env_int("HEADLESS_BROWSER_TIMEOUT_MS", 25000, minimum=3000)
    )
    browser_user_agent: str = field(
        default_factory=lambda: (
            os.environ.get("BROWSER_USER_AGENT", "").strip()
            or (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
            )
        )
    )
    ytdlp_cookiefile: str = field(
        default_factory=lambda: (
            os.environ.get("YTDLP_COOKIEFILE", "").strip()
            or os.environ.get("YOUTUBE_COOKIEFILE", "").strip()
        )
    )
    ytdlp_cookies_b64: str = field(
        default_factory=lambda: (
            os.environ.get("YTDLP_COOKIES_B64", "").strip()
            or os.environ.get("YOUTUBE_COOKIES_B64", "").strip()
        )
    )
    ytdlp_player_client_profiles: tuple[str, ...] = field(
        default_factory=lambda: (
            _env_csv("YTDLP_PLAYER_CLIENTS")
            or (
                "default",
                "android,web",
                "tv_embedded,web_safari",
                "web_embedded,mweb",
            )
        )
    )
    ytdlp_pot_base_url: str = field(default_factory=lambda: _env_base_url("YTDLP_POT_BASE_URL"))
    ytdlp_impersonate: str = field(
        default_factory=lambda: os.environ.get("YTDLP_IMPERSONATE", "chrome").strip().lower()
    )
    ytdlp_js_runtime: str = field(
        default_factory=lambda: os.environ.get("YTDLP_JS_RUNTIME", "").strip().lower()
    )

    @classmethod
    def from_env(cls, **overrides) -> "Settings":
        return cls(**overrides)
