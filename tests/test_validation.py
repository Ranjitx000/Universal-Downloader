"""Tests for URL allowlisting, SSRF checks, timestamp parsing, and sanitizers."""

from __future__ import annotations

import pytest

from downloader.validation import (
    ValidationError,
    extract_youtube_id,
    format_timestamp,
    is_public_ip,
    parse_timestamp,
    sanitize_filename,
    validate_download_request,
    validate_job_id,
    validate_media_url,
    validate_trim_range,
)

PUBLIC_RESOLVER = lambda _host: ["93.184.216.34"]


@pytest.mark.parametrize(
    "url,expected_platform,expected_id",
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ?t=42", "youtube", "dQw4w9WgXcQ"),
        ("https://m.youtube.com/shorts/abcDEF12345", "youtube", "abcDEF12345"),
        ("https://www.instagram.com/reel/Cxyz123/", "instagram", None),
        ("https://fb.watch/abcd1234/", "facebook", None),
        ("https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC", "spotify", None),
    ],
)
def test_validate_media_url_accepts_allowed_platforms(url, expected_platform, expected_id):
    result = validate_media_url(url, check_dns=True, resolver=PUBLIC_RESOLVER)
    assert result.platform == expected_platform
    assert result.youtube_id == expected_id


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "ftp://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://evil.example/?ref=spotify.com",
        "https://spotify.com.evil.example/track/123",
        "https://user:pass@www.youtube.com/watch?v=dQw4w9WgXcQ",
        "http://127.0.0.1:8080/health",
        "http://169.254.169.254/latest/meta-data/",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ\r\nX-Injected: 1",
    ],
)
def test_validate_media_url_blocks_invalid_and_spoofed_hosts(bad_url):
    with pytest.raises(ValidationError):
        validate_media_url(bad_url, check_dns=True, resolver=PUBLIC_RESOLVER)


@pytest.mark.parametrize(
    "private_ip",
    ["127.0.0.1", "10.0.0.5", "172.16.0.1", "192.168.1.10", "169.254.169.254", "::1", "::ffff:127.0.0.1"],
)
def test_validate_media_url_blocks_ssrf_dns_resolution(private_ip):
    assert not is_public_ip(private_ip)
    with pytest.raises(ValidationError, match="restricted"):
        validate_media_url(
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            check_dns=True,
            resolver=lambda _host: [private_ip],
        )


def test_parse_and_format_timestamps():
    assert parse_timestamp(None) is None
    assert parse_timestamp("") is None
    assert parse_timestamp(45) == 45.0
    assert parse_timestamp("90.5") == 90.5
    assert parse_timestamp("01:30") == 90.0
    assert parse_timestamp("01:02:03.500") == 3723.5
    assert format_timestamp(3723.5) == "01:02:03.500"
    assert format_timestamp(90) == "00:01:30"

    for invalid in (-1, True, "01:60", "bad", "99:99:99"):
        with pytest.raises(ValidationError):
            parse_timestamp(invalid)


def test_validate_trim_range_bounds():
    assert validate_trim_range(None, None, max_clip_duration=60) == (None, None)
    assert validate_trim_range(10, 40, max_clip_duration=60, total_duration=100) == (10, 40)

    # Slight metadata float rounding (+1s) clamps cleanly
    assert validate_trim_range(10, 100.5, max_clip_duration=120, total_duration=100) == (10, 100.0)

    with pytest.raises(ValidationError, match="greater"):
        validate_trim_range(40, 40, max_clip_duration=60)
    with pytest.raises(ValidationError, match="maximum"):
        validate_trim_range(0, 120, max_clip_duration=60)
    with pytest.raises(ValidationError, match="exceeds video duration"):
        validate_trim_range(0, 200, max_clip_duration=300, total_duration=100)
    with pytest.raises(ValidationError, match="before video duration"):
        validate_trim_range(120, 140, max_clip_duration=60, total_duration=100)


def test_validate_download_request_normalization_and_rules():
    spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "audio",
            "quality": "1080p",
            "cut_mode": "fast",
            "start_time": "00:15",
            "end_time": "01:00",
        },
        max_clip_duration=120,
        check_dns=True,
        resolver=PUBLIC_RESOLVER,
    )
    assert spec.mode == "mp3"
    assert spec.extension == ".mp3"
    assert spec.mimetype == "audio/mpeg"
    assert spec.quality == "1080"
    assert spec.cut_mode == "fast"
    assert spec.start_time == 15.0
    assert spec.end_time == 60.0
    assert spec.is_trimmed is True

    # Spotify forces audio mode and rejects trimming
    sp_spec = validate_download_request(
        {"url": "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC", "mode": "video"},
        max_clip_duration=120,
        check_dns=False,
    )
    assert sp_spec.mode == "mp3"
    assert sp_spec.mimetype == "audio/mpeg"

    with pytest.raises(ValidationError, match="Spotify"):
        validate_download_request(
            {
                "url": "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
                "start_time": "00:10",
                "end_time": "00:30",
            },
            max_clip_duration=120,
            check_dns=False,
        )

    # Reject channel URL without video ID
    with pytest.raises(ValidationError, match="single YouTube video"):
        validate_download_request(
            {"url": "https://www.youtube.com/@SomeChannel"},
            max_clip_duration=120,
            check_dns=False,
        )


@pytest.mark.parametrize(
    "raw_mode,expected_mode,expected_ext,expected_mime",
    [
        ("mp4", "video", ".mp4", "video/mp4"),
        ("mkv", "mkv", ".mkv", "video/x-matroska"),
        ("webm", "webm", ".webm", "video/webm"),
        ("wav", "wav", ".wav", "audio/wav"),
        ("flac", "flac", ".flac", "audio/flac"),
        ("m4a", "m4a", ".m4a", "audio/mp4"),
    ],
)
def test_validate_download_request_extended_modes_and_qualities(
    raw_mode, expected_mode, expected_ext, expected_mime
):
    spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": raw_mode,
            "quality": "4k",
        },
        max_clip_duration=120,
        check_dns=False,
    )
    assert spec.mode == expected_mode
    assert spec.extension == expected_ext
    assert spec.mimetype == expected_mime
    assert spec.quality == "2160"

    best_spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "mkv",
            "quality": "best",
        },
        max_clip_duration=120,
        check_dns=False,
    )
    assert best_spec.quality == "best"

    sp_flac = validate_download_request(
        {"url": "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC", "mode": "flac"},
        max_clip_duration=120,
        check_dns=False,
    )
    assert sp_flac.mode == "flac"

    sp_mkv = validate_download_request(
        {"url": "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC", "mode": "mkv"},
        max_clip_duration=120,
        check_dns=False,
    )
    assert sp_mkv.mode == "mp3"


def test_validate_gif_mode_options_and_limits():
    gif_spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "gif",
            "gif_fps": 15,
            "gif_width": 640,
            "start_time": "00:05",
            "end_time": "00:15",
        },
        max_clip_duration=300,
        max_gif_duration=30,
        check_dns=False,
    )
    assert gif_spec.mode == "gif"
    assert gif_spec.extension == ".gif"
    assert gif_spec.mimetype == "image/gif"
    assert gif_spec.gif_fps == 15
    assert gif_spec.gif_width == 640

    # Reject GIF longer than max_gif_duration
    with pytest.raises(ValidationError, match="maximum"):
        validate_download_request(
            {
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "mode": "gif",
                "start_time": "00:00",
                "end_time": "00:45",
            },
            max_clip_duration=300,
            max_gif_duration=30,
            check_dns=False,
        )

    # Reject invalid fps/width and Spotify GIF
    with pytest.raises(ValidationError, match="gif_fps"):
        validate_download_request(
            {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "mode": "gif", "gif_fps": 60},
            max_clip_duration=300,
            max_gif_duration=30,
            check_dns=False,
        )
    with pytest.raises(ValidationError, match="Spotify"):
        validate_download_request(
            {"url": "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC", "mode": "gif"},
            max_clip_duration=300,
            max_gif_duration=30,
            check_dns=False,
        )


def test_validate_advanced_framing_and_audio_polish():
    spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "video",
            "aspect_ratio": "9:16",
            "aspect_mode": "pad",
            "fade_in_seconds": 1.5,
            "fade_out_seconds": 2.0,
            "normalize_audio": True,
            "playback_speed": 1.5,
        },
        max_clip_duration=300,
        check_dns=False,
    )
    assert spec.aspect_ratio == "9:16"
    assert spec.aspect_mode == "pad"
    assert spec.fade_in_seconds == 1.5
    assert spec.fade_out_seconds == 2.0
    assert spec.normalize_audio is True
    assert spec.playback_speed == 1.5
    assert spec.has_filters is True

    # Audio modes ignore aspect_ratio; GIF ignores fade/normalize
    audio_spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "mp3",
            "aspect_ratio": "9:16",
        },
        max_clip_duration=300,
        check_dns=False,
    )
    assert audio_spec.aspect_ratio == "original"

    gif_spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "gif",
            "fade_in_seconds": 2,
            "normalize_audio": True,
            "start_time": "00:00",
            "end_time": "00:10",
        },
        max_clip_duration=300,
        max_gif_duration=30,
        check_dns=False,
    )
    assert gif_spec.fade_in_seconds == 0.0
    assert gif_spec.normalize_audio is False

    for bad_payload in (
        {"aspect_ratio": "16:10"},
        {"aspect_mode": "stretch"},
        {"fade_in_seconds": 15},
        {"playback_speed": 3.0},
    ):
        with pytest.raises(ValidationError):
            validate_download_request(
                {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", **bad_payload},
                max_clip_duration=300,
                check_dns=False,
            )


def test_sanitize_filename_and_job_id():
    assert sanitize_filename('My: Cool/Video* "Clip"?') == "My Cool Video Clip"
    assert sanitize_filename("CON") == "media"
    assert sanitize_filename("../../../etc/passwd") == "etc passwd"
    assert sanitize_filename("") == "media"
    assert extract_youtube_id("https://www.youtube.com/watch?v=short") is None

    valid_uuid = "123e4567-e89b-12d3-a456-426614174000"
    assert validate_job_id(valid_uuid) == valid_uuid
    with pytest.raises(ValidationError):
        validate_job_id("../../secret")
