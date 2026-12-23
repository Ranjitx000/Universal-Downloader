"""Tests for outbound reverse-proxy IP rotation and headless browser fallback."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from downloader.browser import BrowserPageResult, fetch_page_with_browser, write_netscape_cookies
from downloader.config import Settings
from downloader.providers import build_ytdlp_options, fetch_spotify_metadata
from downloader.proxy import (
    ProxyPool,
    is_bot_challenge_error,
    is_retryable_network_error,
    normalize_proxy_url,
    redact_proxy_url,
    run_with_proxy_failover,
    to_playwright_proxy,
    to_requests_proxies,
)
from downloader.service import MediaService
from downloader.validation import validate_media_url


def test_proxy_normalization_and_redaction():
    assert normalize_proxy_url("10.0.0.1:8080") == "http://10.0.0.1:8080"
    assert normalize_proxy_url("socks5://user:secret@1.2.3.4:1080") == "socks5://user:secret@1.2.3.4:1080"
    assert normalize_proxy_url("ftp://1.2.3.4:21") is None
    assert normalize_proxy_url("") is None

    assert redact_proxy_url("http://alice:hunter2@203.0.113.5:3128") == "http://***@203.0.113.5:3128"
    assert redact_proxy_url("socks5://203.0.113.6:1080") == "socks5://203.0.113.6:1080"
    assert redact_proxy_url(None) == "direct"


def test_proxy_formatting_helpers():
    assert to_requests_proxies("http://1.2.3.4:8080") == {
        "http": "http://1.2.3.4:8080",
        "https": "http://1.2.3.4:8080",
    }
    assert to_requests_proxies(None) is None

    pw = to_playwright_proxy("http://user1:pass1@198.51.100.2:8000")
    assert pw == {
        "server": "http://198.51.100.2:8000",
        "username": "user1",
        "password": "pass1",
    }
    assert to_playwright_proxy(None) is None


def test_proxy_pool_round_robin_and_cooldown():
    pool = ProxyPool(
        [
            "http://198.51.100.1:8080",
            "http://198.51.100.2:8080",
            "http://198.51.100.1:8080",  # duplicate ignored
        ],
        strategy="round_robin",
        cooldown_seconds=60,
    )
    assert len(pool) == 2
    assert pool.acquire() == "http://198.51.100.1:8080"
    assert pool.acquire() == "http://198.51.100.2:8080"

    pool.mark_failed("http://198.51.100.1:8080")
    assert pool.acquire() == "http://198.51.100.2:8080"
    assert pool.acquire() == "http://198.51.100.2:8080"

    summary = pool.status_summary()
    assert summary["configured"] == 2
    assert summary["healthy"] == 1
    assert summary["cooling_down"] == 1

    pool.mark_success("http://198.51.100.1:8080")
    assert pool.status_summary()["healthy"] == 2


def test_run_with_proxy_failover_rotates_on_retryable_error():
    pool = ProxyPool(
        ["http://198.51.100.10:8080", "http://198.51.100.11:8080"],
        cooldown_seconds=60,
    )
    seen: list[str | None] = []

    def _fn(proxy_url: str | None) -> str:
        seen.append(proxy_url)
        if len(seen) == 1:
            raise RuntimeError("HTTP Error 429: Too Many Requests")
        return f"ok:{proxy_url}"

    result = run_with_proxy_failover(pool, _fn, max_retries=2)
    assert result == "ok:http://198.51.100.11:8080"
    assert seen == ["http://198.51.100.10:8080", "http://198.51.100.11:8080"]


def test_run_with_proxy_failover_does_not_retry_non_retryable():
    pool = ProxyPool(["http://198.51.100.10:8080", "http://198.51.100.11:8080"])
    seen: list[str | None] = []

    def _fn(proxy_url: str | None) -> str:
        seen.append(proxy_url)
        raise ValueError("Invalid media format")

    with pytest.raises(ValueError, match="Invalid media format"):
        run_with_proxy_failover(pool, _fn, max_retries=2)
    assert len(seen) == 1


def test_error_classifiers():
    assert is_retryable_network_error(RuntimeError("HTTP 403 Forbidden"))
    assert is_retryable_network_error(RuntimeError("Sign in to confirm you're not a bot"))
    assert is_bot_challenge_error(RuntimeError("Sign in to confirm you're not a bot"))
    assert not is_bot_challenge_error(RuntimeError("Video unavailable"))


def test_settings_loads_proxy_and_browser_env(monkeypatch, tmp_path):
    monkeypatch.setenv("OUTBOUND_PROXIES", "http://u:p@1.1.1.1:8080, socks5://2.2.2.2:1080")
    monkeypatch.setenv("PROXY_ROTATION_STRATEGY", "random")
    monkeypatch.setenv("PROXY_COOLDOWN_SECONDS", "120")
    monkeypatch.setenv("HEADLESS_BROWSER_ENABLED", "true")
    monkeypatch.setenv("BROWSER_USER_AGENT", "CustomChrome/134.0")

    cfg = Settings.from_env(download_dir=tmp_path, start_reaper=False)
    assert cfg.outbound_proxies == ("http://u:p@1.1.1.1:8080", "socks5://2.2.2.2:1080")
    assert cfg.proxy_rotation_strategy == "random"
    assert cfg.proxy_cooldown_seconds == 120
    assert cfg.headless_browser_enabled is True
    assert cfg.browser_user_agent == "CustomChrome/134.0"


def test_build_ytdlp_options_sets_proxy_cookiefile_and_ua(tmp_path):
    cfg = Settings.from_env(download_dir=tmp_path, start_reaper=False)
    opts = build_ytdlp_options(
        output_template="out.%(ext)s",
        ffmpeg_path="ffmpeg",
        mode="video",
        quality="720",
        settings=cfg,
        proxy_url="http://198.51.100.5:8080",
        cookiefile="/tmp/cookies.txt",
    )
    assert opts["proxy"] == "http://198.51.100.5:8080"
    assert opts["cookiefile"] == "/tmp/cookies.txt"
    assert opts["user_agent"] == cfg.browser_user_agent


def test_write_netscape_cookies_and_disabled_browser(tmp_path):
    cookie_file = write_netscape_cookies(
        [
            {
                "domain": ".youtube.com",
                "path": "/",
                "secure": True,
                "expires": 1800000000,
                "name": "VISITOR_INFO1_LIVE",
                "value": "abc123",
            }
        ],
        tmp_path / "cookies.txt",
    )
    text = cookie_file.read_text(encoding="utf-8")
    assert ".youtube.com\tTRUE\t/\tTRUE\t1800000000\tVISITOR_INFO1_LIVE\tabc123" in text

    disabled_cfg = Settings.from_env(
        download_dir=tmp_path,
        start_reaper=False,
        headless_browser_enabled=False,
    )
    assert fetch_page_with_browser("https://example.com", settings=disabled_cfg) is None


def test_spotify_metadata_uses_proxy_and_headless_browser_fallback(tmp_path):
    cfg = Settings.from_env(
        download_dir=tmp_path,
        start_reaper=False,
        allow_unsafe_local_dns=True,
        outbound_proxies=("http://198.51.100.20:8080",),
    )
    pool = ProxyPool.from_settings(cfg)

    blocked_resp = MagicMock()
    blocked_resp.status_code = 403
    session = MagicMock()
    session.get.return_value = blocked_resp

    fake_page = BrowserPageResult(
        url="https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
        title="Never Gonna Give You Up - song by Rick Astley | Spotify",
        html=(
            "<html><head>"
            "<meta property='og:title' content='Never Gonna Give You Up'>"
            "<meta property='og:description' content='Rick Astley · Song · 1987'>"
            "<meta property='og:image' content='https://i.scdn.co/image/test'>"
            "</head></html>"
        ),
        cookies=(),
    )

    with patch("downloader.providers.fetch_page_with_browser", return_value=fake_page) as mock_browser:
        meta = fetch_spotify_metadata(
            "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
            settings=cfg,
            session=session,
            proxy_pool=pool,
        )

    assert meta == {
        "track": "Never Gonna Give You Up",
        "artist": "Rick Astley",
        "thumbnail": "https://i.scdn.co/image/test",
    }
    session.get.assert_called_once()
    assert session.get.call_args.kwargs["proxies"] == {
        "http": "http://198.51.100.20:8080",
        "https": "http://198.51.100.20:8080",
    }
    mock_browser.assert_called_once()


def test_service_ytdlp_bot_challenge_triggers_browser_cookies_and_cleans_up(tmp_path):
    cfg = Settings.from_env(
        download_dir=tmp_path,
        start_reaper=False,
        allow_unsafe_local_dns=True,
        outbound_proxies=("http://198.51.100.30:8080", "http://198.51.100.31:8080"),
        ytdlp_player_client_profiles=("default",),
    )
    svc = MediaService(cfg)
    cookie_path = tmp_path / "temp_cookies.txt"
    cookie_path.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    captured_opts: list[dict] = []

    class FakeYDL:
        def __init__(self, opts):
            captured_opts.append(dict(opts))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            if "cookiefile" not in captured_opts[-1]:
                raise RuntimeError("Sign in to confirm you're not a bot")
            return {"id": "dQw4w9WgXcQ", "title": "Recovered Video", "duration": 42}

    validated = validate_media_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ", check_dns=False)
    try:
        with (
            patch("downloader.service.yt_dlp.YoutubeDL", side_effect=FakeYDL),
            patch("downloader.service.extract_cookies_with_browser", return_value=cookie_path) as mock_cookies,
        ):
            info = svc.fetch_info(validated)
    finally:
        svc.executor.shutdown(wait=False)
        svc.preview_executor.shutdown(wait=False)

    assert info["title"] == "Recovered Video"
    mock_cookies.assert_called_once()
    assert len(captured_opts) == 3  # 2 proxy attempts + 1 cookiefile retry
    assert captured_opts[0]["proxy"] == "http://198.51.100.30:8080"
    assert captured_opts[1]["proxy"] == "http://198.51.100.31:8080"
    assert captured_opts[2]["cookiefile"] == str(cookie_path)
    assert not Path(cookie_path).exists()


def test_health_endpoint_reports_proxy_summary(tmp_path):
    from app import create_app

    cfg = Settings.from_env(
        download_dir=tmp_path,
        start_reaper=False,
        outbound_proxies=("http://user:secret@198.51.100.50:8080",),
    )
    app = create_app(cfg)
    client = app.test_client()
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "proxies" in data
    assert data["proxies"]["configured"] == 1
    assert data["proxies"]["endpoints"] == ["http://***@198.51.100.50:8080"]
    assert "headless_browser" in data
    assert data["cookiefile_configured"] is False


def test_sanitize_provider_error_distinguishes_bot_check_from_private():
    from downloader.providers import sanitize_provider_error

    bot_err = RuntimeError("ERROR: [youtube] 3ZIzDuYaA6M: Sign in to confirm you’re not a bot.")
    assert "anti-bot" in sanitize_provider_error(bot_err).lower()

    priv_err = RuntimeError("Private video. Sign in if you've been granted access to this video")
    assert "private" in sanitize_provider_error(priv_err).lower()


def test_configured_base64_cookies_are_passed_to_ytdlp(tmp_path):
    import base64

    raw_cookies = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1800000000\tSID\txyz\n"
    b64 = base64.b64encode(raw_cookies.encode("utf-8")).decode("ascii")
    cfg = Settings.from_env(
        download_dir=tmp_path,
        start_reaper=False,
        allow_unsafe_local_dns=True,
        ytdlp_cookies_b64=b64,
    )
    svc = MediaService(cfg)
    seen_opts: list[dict] = []

    class FakeYDL:
        def __init__(self, opts):
            seen_opts.append(dict(opts))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            return {"id": "3ZIzDuYaA6M", "title": "Cookie Video", "duration": 10}

    validated = validate_media_url("https://www.youtube.com/watch?v=3ZIzDuYaA6M", check_dns=False)
    try:
        with patch("downloader.service.yt_dlp.YoutubeDL", side_effect=FakeYDL):
            info = svc.fetch_info(validated)
    finally:
        svc.executor.shutdown(wait=False)
        svc.preview_executor.shutdown(wait=False)

    assert info["title"] == "Cookie Video"
    assert svc.get_health()["cookiefile_configured"] is True
    assert Path(seen_opts[0]["cookiefile"]).read_text(encoding="utf-8") == raw_cookies


def test_service_ytdlp_player_client_fallback_and_pot_provider(tmp_path):
    cfg = Settings.from_env(
        download_dir=tmp_path,
        start_reaper=False,
        allow_unsafe_local_dns=True,
        headless_browser_enabled=False,
        ytdlp_player_client_profiles=("default", "android,web"),
        ytdlp_pot_base_url="http://127.0.0.1:4416",
    )
    svc = MediaService(cfg)
    seen_opts: list[dict] = []

    class FakeYDL:
        def __init__(self, opts):
            seen_opts.append(dict(opts))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            extra = seen_opts[-1].get("extractor_args") or {}
            if "youtube" not in extra:
                raise RuntimeError("Sign in to confirm you’re not a bot.")
            return {"id": "3ZIzDuYaA6M", "title": "Fallback Client Video", "duration": 25}

    validated = validate_media_url("https://www.youtube.com/watch?v=3ZIzDuYaA6M", check_dns=False)
    try:
        with patch("downloader.service.yt_dlp.YoutubeDL", side_effect=FakeYDL):
            info = svc.fetch_info(validated)
    finally:
        svc.executor.shutdown(wait=False)
        svc.preview_executor.shutdown(wait=False)

    assert info["title"] == "Fallback Client Video"
    assert len(seen_opts) == 2
    assert seen_opts[0]["extractor_args"]["youtubepot-bgutilhttp"] == {
        "base_url": ["http://127.0.0.1:4416"]
    }
    assert seen_opts[1]["extractor_args"]["youtube"] == {
        "player_client": ["android", "web"]
    }
    health = svc.get_health()
    assert health["pot_provider_configured"] is True
    assert health["player_client_profiles"] == ["default", "android,web"]
