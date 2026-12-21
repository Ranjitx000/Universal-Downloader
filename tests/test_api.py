"""Integration tests for Flask API endpoints, security headers, and Spotify/trim workflows."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from downloader.validation import validate_download_request


def test_health_and_security_headers(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok"}
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert "Content-Security-Policy" in resp.headers
    assert "X-Request-ID" in resp.headers

    api_health = client.get("/api/health")
    assert api_health.status_code == 200
    data = api_health.get_json()
    assert data["status"] == "ok"
    assert "limits" in data

    # Debug endpoint disabled by default
    assert client.get("/api/debug/ffmpeg").status_code == 404


def test_static_frontend_and_invalid_job_ids(client):
    home = client.get("/")
    assert home.status_code == 200
    assert b"RP Cut" in home.data

    assert client.get("/api/status/not-a-uuid").status_code == 400
    assert client.get("/api/file/not-a-uuid").status_code == 400
    assert client.get("/api/status/123e4567-e89b-12d3-a456-426614174000").status_code == 404


def test_info_validation_and_rate_limit(client, fake_ytdlp_factory):
    bad = client.post("/api/info", json={"url": "https://evil.example/?spotify.com"})
    assert bad.status_code == 400

    fake_info = {
        "id": "dQw4w9WgXcQ",
        "title": "Sample Video",
        "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
        "uploader": "Channel",
        "duration": 180,
        "formats": [{"height": 1080}, {"height": 720}, {"height": 360}],
        "is_live": False,
    }
    with patch("downloader.service.yt_dlp.YoutubeDL", side_effect=fake_ytdlp_factory(fake_info)):
        for _ in range(4):
            ok = client.post("/api/info", json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"})
            assert ok.status_code == 200
            body = ok.get_json()
            assert body["youtube_id"] == "dQw4w9WgXcQ"
            assert body["duration"] == 180.0
            assert "1080" in body["available_qualities"]

    # 6th info request (1 bad + 4 ok + 1 extra) hits info_rate_limit=5
    limited = client.post("/api/info", json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"})
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers


def test_download_job_validation_and_queue_contract(client, service):
    # Invalid trim bounds rejected synchronously with 400
    bad_trim = client.post(
        "/api/download_job",
        json={
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "video",
            "quality": "1080",
            "start_time": "02:00",
            "end_time": "01:00",
        },
    )
    assert bad_trim.status_code == 400

    # Valid job enqueued (stub executor submit so test stays synchronous/deterministic)
    with patch.object(service.executor, "submit"):
        ok = client.post(
            "/api/download_job",
            json={
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "mode": "video",
                "quality": "1080",
                "cut_mode": "accurate",
                "start_time": "00:10",
                "end_time": "00:40",
            },
        )
    assert ok.status_code == 202
    data = ok.get_json()
    assert data["status"] == "pending"
    status_resp = client.get(f"/api/status/{data['job_id']}")
    assert status_resp.status_code == 200
    status_body = status_resp.get_json()
    assert "filename" not in status_body
    assert status_body["is_trimmed"] is True


def test_spotify_job_persists_audio_extension_and_mimetype(client, service, fake_ytdlp_factory):
    """Regression test: Spotify URL with mode='video' must serve .mp3 / audio/mpeg."""
    spec = validate_download_request(
        {
            "url": "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
            "mode": "video",
        },
        max_clip_duration=300,
        check_dns=False,
    )
    job = service.enqueue_download(spec, submit_async=False)
    job_id = job["job_id"]

    def _write_fake_mp3(_url, _inst):
        (service.settings.download_dir / f"{job_id}.mp3").write_bytes(b"ID3-fake-audio")

    with (
        patch("downloader.service.get_ffmpeg_path", return_value="ffmpeg"),
        patch(
            "downloader.service.fetch_spotify_metadata",
            return_value={"track": "Test Song", "artist": "Test Artist", "thumbnail": ""},
        ),
        patch(
            "downloader.service.yt_dlp.YoutubeDL",
            side_effect=fake_ytdlp_factory({"title": "Test Song"}, on_download=_write_fake_mp3),
        ),
        patch(
            "downloader.service.analyze_media",
            return_value={"container": "mp3", "video_codec": "none", "audio_codec": "mp3"},
        ),
    ):
        service.run_job(job_id, spec)

    status = service.get_public_job(job_id)
    assert status["status"] == "completed"
    assert status["mode"] == "mp3"
    assert status["extension"] == ".mp3"
    assert status["mimetype"] == "audio/mpeg"

    dl_resp = client.get(f"/api/file/{job_id}")
    assert dl_resp.status_code == 200
    assert dl_resp.mimetype == "audio/mpeg"
    assert ".mp3" in dl_resp.headers["Content-Disposition"]
    assert dl_resp.data == b"ID3-fake-audio"


def test_youtube_trim_job_runs_ffmpeg_and_removes_source(client, service, fake_ytdlp_factory):
    spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "video",
            "quality": "720",
            "cut_mode": "accurate",
            "start_time": "00:10",
            "end_time": "00:25",
        },
        max_clip_duration=300,
        check_dns=False,
    )
    job = service.enqueue_download(spec, submit_async=False)
    job_id = job["job_id"]
    src_file = service.settings.download_dir / f"{job_id}_src.mp4"

    def _write_src(_url, _inst):
        src_file.write_bytes(b"source-mp4-data")

    def _fake_trim(**kwargs):
        Path(kwargs["output_path"]).write_bytes(b"trimmed-mp4-data")
        return "accurate"

    with (
        patch("downloader.service.get_ffmpeg_path", return_value="ffmpeg"),
        patch(
            "downloader.service.yt_dlp.YoutubeDL",
            side_effect=fake_ytdlp_factory(
                {"title": "Trim Demo", "duration": 120, "is_live": False},
                on_download=_write_src,
            ),
        ),
        patch("downloader.service.trim_media", side_effect=_fake_trim) as mock_trim,
        patch(
            "downloader.service.analyze_media",
            return_value={"container": "mp4", "video_codec": "h264", "audio_codec": "aac", "duration": 15.0},
        ),
    ):
        service.run_job(job_id, spec)

    assert mock_trim.called
    assert not src_file.exists()  # temp source cleaned immediately

    status = service.get_public_job(job_id)
    assert status["status"] == "completed"
    assert status["cut_mode_used"] == "accurate"

    dl_resp = client.get(f"/api/file/{job_id}")
    assert dl_resp.status_code == 200
    assert dl_resp.mimetype == "video/mp4"
    assert "Trim Demo_clip.mp4" in dl_resp.headers["Content-Disposition"]
    assert dl_resp.data == b"trimmed-mp4-data"


def test_extended_format_providers_and_download_contract(client, service):
    from downloader.config import Settings
    from downloader.providers import build_video_format_selector, build_ytdlp_options

    assert "height<=" not in build_video_format_selector("best", mode="mkv")
    assert "ext=webm" in build_video_format_selector("2160", mode="webm")
    flac_opts = build_ytdlp_options(
        output_template="out.%(ext)s",
        ffmpeg_path="ffmpeg",
        mode="flac",
        quality="best",
        settings=Settings(start_reaper=False),
    )
    assert flac_opts["postprocessors"][0]["preferredcodec"] == "flac"
    assert "preferredquality" not in flac_opts["postprocessors"][0]

    with patch.object(service.executor, "submit"):
        ok = client.post(
            "/api/download_job",
            json={
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "mode": "mkv",
                "quality": "2160",
            },
        )
    assert ok.status_code == 202
    assert ok.get_json()["mode"] == "mkv"


def test_gif_job_serves_image_gif_and_cleans_source(client, service, fake_ytdlp_factory):
    spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "gif",
            "gif_fps": 12,
            "gif_width": 480,
            "start_time": "00:02",
            "end_time": "00:07",
        },
        max_clip_duration=300,
        max_gif_duration=30,
        check_dns=False,
    )
    job = service.enqueue_download(spec, submit_async=False)
    job_id = job["job_id"]
    src_file = service.settings.download_dir / f"{job_id}_src.mp4"

    def _write_src(_url, _inst):
        src_file.write_bytes(b"mp4-src")

    def _fake_gif(**kwargs):
        assert kwargs["mode"] == "gif"
        assert kwargs["gif_fps"] == 12
        assert kwargs["gif_width"] == 480
        Path(kwargs["output_path"]).write_bytes(b"GIF89a-fake")
        return "accurate"

    with (
        patch("downloader.service.get_ffmpeg_path", return_value="ffmpeg"),
        patch(
            "downloader.service.yt_dlp.YoutubeDL",
            side_effect=fake_ytdlp_factory(
                {"title": "Funny Clip", "duration": 60, "is_live": False},
                on_download=_write_src,
            ),
        ),
        patch("downloader.service.trim_media", side_effect=_fake_gif),
        patch(
            "downloader.service.analyze_media",
            return_value={"container": "gif", "video_codec": "gif", "audio_codec": "none", "duration": 5.0},
        ),
    ):
        service.run_job(job_id, spec)

    assert not src_file.exists()
    dl_resp = client.get(f"/api/file/{job_id}")
    assert dl_resp.status_code == 200
    assert dl_resp.mimetype == "image/gif"
    assert ".gif" in dl_resp.headers["Content-Disposition"]
    assert dl_resp.data == b"GIF89a-fake"


def test_info_returns_chapters_and_subtitle_tracks(client, fake_ytdlp_factory):
    fake_info = {
        "id": "dQw4w9WgXcQ",
        "title": "Chaptered Video",
        "duration": 200,
        "is_live": False,
        "chapters": [
            {"title": "Intro", "start_time": 0, "end_time": 45},
            {"title": "Demo", "start_time": 45, "end_time": 120},
            {"title": "Invalid", "start_time": 150, "end_time": 150},
        ],
        "subtitles": {"en": [{"name": "English"}]},
    }
    with patch("downloader.service.yt_dlp.YoutubeDL", side_effect=fake_ytdlp_factory(fake_info)):
        resp = client.post("/api/info", json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert len(body["chapters"]) == 2
    assert body["chapters"][1]["title"] == "Demo"
    assert body["subtitle_tracks"] == [{"lang": "en", "name": "English", "auto": False}]
