"""Tests for pysubs2 styled ASS caption burn-in and OpenCV/MediaPipe smart crop tracking."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pysubs2
import pytest

from downloader.captions_burner import build_styled_ass_file, escape_ffmpeg_ass_path
from downloader.media import build_trim_command, resolve_output_dimensions
from downloader.smart_crop import (
    SmartCropResult,
    build_crop_x_expression,
    compress_keyframes,
    smooth_trajectory,
)
from downloader.validation import ValidationError, validate_download_request


def test_build_styled_ass_file_shifts_and_speeds(tmp_path: Path):
    vtt = """WEBVTT

00:00:05.000 --> 00:00:08.000
Before clip window

00:00:10.000 --> 00:00:16.000
Welcome to the vertical short demo clip today

00:00:25.000 --> 00:00:28.000
After clip window
"""
    for style_name in ("bold", "highlight", "minimal"):
        out = tmp_path / f"{style_name}.ass"
        count = build_styled_ass_file(
            vtt,
            out,
            style_name=style_name,
            play_res_x=1080,
            play_res_y=1920,
            clip_start=10.0,
            clip_end=18.0,
            playback_speed=2.0,
        )
        assert count >= 1
        loaded = pysubs2.load(str(out), encoding="utf-8")
        assert loaded.info["PlayResX"] == "1080"
        assert loaded.info["PlayResY"] == "1920"
        # 6s cue at 2x speed starts at 0ms and finishes around 3000ms
        assert loaded.events[0].start == 0
        assert 2950 <= loaded.events[-1].end <= 3050
        joined = " ".join(ev.text for ev in loaded.events)
        assert "Before" not in joined and "After" not in joined
        if style_name == "bold":
            assert "WELCOME" in joined

    escaped = escape_ffmpeg_ass_path(Path(r"D:\Universal-Downloader-main\downloads\a,b'c.ass"))
    assert "\\:" in escaped
    assert "\\," in escaped
    assert "\\'" in escaped


def test_smart_crop_trajectory_and_ffmpeg_expression():
    obs = [
        (0.0, None),
        (1.0, 0.2),
        (2.0, 0.21),  # inside deadzone
        (3.0, 0.8),
        (4.0, None),
    ]
    smoothed = smooth_trajectory(obs, alpha=0.5, deadzone=0.04)
    assert len(smoothed) == 5
    # Initial missing value back-filled from 0.2
    assert smoothed[0][1] == 0.2
    # Deadzone holds value steady on small jitter
    assert smoothed[2][1] == 0.2
    # Jump to 0.8 moves smoothly toward target (0.2 + 0.5*0.6 = 0.5)
    assert smoothed[3][1] == 0.5

    # Missing all detections returns empty list
    assert smooth_trajectory([(0.0, None), (1.0, None)]) == []

    keys = compress_keyframes([(float(i), 0.2 + i * 0.02) for i in range(30)], max_keyframes=8)
    assert len(keys) == 8
    expr = build_crop_x_expression(keys)
    assert expr is not None
    assert expr.startswith("clip((") and "iw-ow" in expr
    assert "if(lt(t," in expr

    single = build_crop_x_expression([(0.0, 0.75)])
    assert single == "clip(0.7500*iw-ow/2,0,iw-ow)"


def test_build_trim_command_chains_smart_crop_and_ass_subtitles(tmp_path: Path):
    ass_file = tmp_path / "caps.ass"
    ass_file.write_text("[Script Info]\n", encoding="utf-8")
    assert resolve_output_dimensions("9:16", quality="1080") == (1080, 1920)
    assert resolve_output_dimensions("1:1", quality="720") == (720, 720)

    cmd = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.mp4",
        output_path="out.mp4",
        mode="video",
        cut_mode="fast",
        start_time=5.0,
        end_time=20.0,
        quality="1080",
        aspect_ratio="9:16",
        aspect_mode="crop",
        dynamic_crop_x="clip(0.6500*iw-ow/2,0,iw-ow)",
        ass_subtitle_path=str(ass_file),
    )
    assert "libx264" in cmd
    vf = cmd[cmd.index("-vf") + 1]
    assert "crop=1080:1920:x='clip(0.6500*iw-ow/2,0,iw-ow)':y=0" in vf
    assert "ass='" in vf
    assert vf.index("crop=") < vf.index("ass='")


def test_validate_smart_crop_and_burn_captions_rules():
    spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "video",
            "aspect_ratio": "9:16",
            "aspect_mode": "crop",
            "smart_crop": True,
            "burn_captions": True,
            "caption_lang": "en-US",
            "caption_auto": True,
            "caption_style": "highlight",
        },
        max_clip_duration=300,
        check_dns=False,
    )
    assert spec.smart_crop is True
    assert spec.burn_captions is True
    assert spec.caption_lang == "en-US"
    assert spec.caption_auto is True
    assert spec.caption_style == "highlight"
    assert spec.has_filters is True

    # Letterbox or original disables smart_crop automatically
    pad_spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "video",
            "aspect_ratio": "9:16",
            "aspect_mode": "pad",
            "smart_crop": True,
        },
        max_clip_duration=300,
        check_dns=False,
    )
    assert pad_spec.smart_crop is False

    # Audio disables both smart_crop and burn_captions
    audio_spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "mp3",
            "smart_crop": True,
            "burn_captions": True,
        },
        max_clip_duration=300,
        check_dns=False,
    )
    assert audio_spec.smart_crop is False
    assert audio_spec.burn_captions is False

    # Rejects unsafe caption_lang and unknown style
    with pytest.raises(ValidationError, match="caption_lang"):
        validate_download_request(
            {
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "burn_captions": True,
                "caption_lang": "../evil",
            },
            max_clip_duration=300,
            check_dns=False,
        )
    with pytest.raises(ValidationError, match="caption_style"):
        validate_download_request(
            {
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "caption_style": "neon",
            },
            max_clip_duration=300,
            check_dns=False,
        )


def test_service_run_job_burns_captions_and_tracks_face(service, fake_ytdlp_factory):
    spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "video",
            "quality": "1080",
            "aspect_ratio": "9:16",
            "aspect_mode": "crop",
            "smart_crop": True,
            "burn_captions": True,
            "caption_lang": "en",
            "caption_style": "bold",
            "start_time": "00:00",
            "end_time": "00:10",
        },
        max_clip_duration=300,
        check_dns=False,
    )
    job = service.enqueue_download(spec, submit_async=False)
    job_id = job["job_id"]
    src_file = service.settings.download_dir / f"{job_id}_src.mp4"
    ass_file = service.settings.download_dir / f"{job_id}_caps.ass"

    def _write_src(_url, _inst):
        src_file.write_bytes(b"source-video")

    def _fake_trim(**kwargs):
        assert kwargs["dynamic_crop_x"] == "clip(0.3500*iw-ow/2,0,iw-ow)"
        assert kwargs["ass_subtitle_path"] and Path(kwargs["ass_subtitle_path"]).is_file()
        Path(kwargs["output_path"]).write_bytes(b"rendered-short")
        return "accurate"

    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\nHello Shorts\n"
    with (
        patch("downloader.service.get_ffmpeg_path", return_value="ffmpeg"),
        patch(
            "downloader.service.yt_dlp.YoutubeDL",
            side_effect=fake_ytdlp_factory(
                {"title": "Track Demo", "duration": 60, "is_live": False},
                on_download=_write_src,
            ),
        ),
        patch(
            "downloader.service.compute_smart_crop_expression",
            return_value=SmartCropResult("clip(0.3500*iw-ow/2,0,iw-ow)", "opencv_haar", 12, 20),
        ),
        patch(
            "downloader.service.download_subtitle_content",
            return_value=("Track Demo", "en", vtt, False),
        ),
        patch("downloader.service.trim_media", side_effect=_fake_trim),
        patch(
            "downloader.service.analyze_media",
            return_value={"container": "mp4", "video_codec": "h264", "audio_codec": "aac", "duration": 10.0},
        ),
    ):
        service.run_job(job_id, spec)

    status = service.get_public_job(job_id)
    assert status["status"] == "completed"
    assert status["smart_crop_used"] == "opencv_haar"
    assert status["captions_burned"] is True
    assert not src_file.exists()
    assert not ass_file.exists()  # temp ASS cleaned up in finally
