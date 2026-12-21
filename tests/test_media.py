"""Tests for FFmpeg command construction, fallback logic, and FFprobe parsing."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from downloader.media import analyze_media, build_trim_command, is_path_within, trim_media
from downloader.providers import sanitize_provider_error


def test_build_trim_command_accurate_video():
    cmd = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.mp4",
        output_path="out.mp4",
        mode="video",
        cut_mode="accurate",
        start_time=12.5,
        end_time=42.5,
    )
    assert cmd[cmd.index("-ss") + 1] == "12.500"
    assert cmd.index("-ss") < cmd.index("-i")
    assert cmd[cmd.index("-t") + 1] == "30.000"
    assert "libx264" in cmd
    assert "aac" in cmd
    assert "+faststart" in cmd


def test_build_trim_command_fast_copy_video_and_audio():
    vid_cmd = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.mp4",
        output_path="out.mp4",
        mode="video",
        cut_mode="fast",
        start_time=5.0,
        end_time=20.0,
    )
    assert "-c" in vid_cmd and vid_cmd[vid_cmd.index("-c") + 1] == "copy"
    assert vid_cmd[vid_cmd.index("-t") + 1] == "15.000"

    mp3_cmd = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.webm",
        output_path="out.mp3",
        mode="mp3",
        cut_mode="accurate",
        start_time=0.0,
        end_time=10.0,
    )
    assert "-vn" in mp3_cmd
    assert "libmp3lame" in mp3_cmd
    assert "-ss" not in mp3_cmd

    m4a_cmd = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.m4a",
        output_path="out.m4a",
        mode="m4a",
        cut_mode="accurate",
        start_time=10.0,
        end_time=None,
    )
    assert "-vn" in m4a_cmd
    assert "-t" not in m4a_cmd
    assert "aac" in m4a_cmd


def test_trim_media_falls_back_from_fast_to_accurate(tmp_path: Path):
    src = tmp_path / "src.webm"
    out = tmp_path / "out.mp4"
    src.write_bytes(b"video")

    calls = []

    def _fake_run(cmd, timeout=300):
        calls.append(cmd)
        if "copy" in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "codec not compatible with mp4")
        out.write_bytes(b"fixed-mp4")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with patch("downloader.media.run_ffmpeg_command", side_effect=_fake_run):
        used = trim_media(
            ffmpeg_path="ffmpeg",
            input_path=str(src),
            output_path=str(out),
            mode="video",
            cut_mode="fast",
            start_time=2.0,
            end_time=12.0,
        )

    assert used == "accurate_fallback"
    assert len(calls) == 2
    assert "libx264" in calls[1]


def test_analyze_media_parses_ffprobe_json(tmp_path: Path):
    sample = tmp_path / "clip.mp4"
    sample.write_bytes(b"12345")
    payload = {
        "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "15.25"},
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 1280, "height": 720},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
    }

    with patch("downloader.media.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess([], 0, json.dumps(payload), "")
        report = analyze_media(str(sample), ffprobe_path="ffprobe")

    assert report["container"] == "mp4"
    assert report["video_codec"] == "h264"
    assert report["audio_codec"] == "aac"
    assert report["duration"] == 15.25
    assert report["width"] == 1280
    assert report["size_bytes"] == 5


def test_is_path_within_blocks_traversal(tmp_path: Path):
    base = tmp_path / "downloads"
    base.mkdir()
    inside = base / "clip.mp4"
    outside = tmp_path / "secret.txt"
    assert is_path_within(inside, base) is True
    assert is_path_within(outside, base) is False
    assert is_path_within(base / ".." / "secret.txt", base) is False


def test_sanitize_provider_error_surfaces_missing_ffmpeg():
    msg = sanitize_provider_error(RuntimeError("FFmpeg is not installed on the server."))
    assert "ffmpeg" in msg.lower()
    assert "install_ffmpeg.py" in msg


def test_build_trim_command_extended_containers_and_audio():
    mkv_cmd = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.mp4",
        output_path="out.mkv",
        mode="mkv",
        cut_mode="accurate",
        start_time=1.0,
        end_time=6.0,
    )
    assert "libx264" in mkv_cmd and "+faststart" not in mkv_cmd

    webm_cmd = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.webm",
        output_path="out.webm",
        mode="webm",
        cut_mode="accurate",
        start_time=1.0,
        end_time=6.0,
    )
    assert "libvpx-vp9" in webm_cmd and "libopus" in webm_cmd

    wav_cmd = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.webm",
        output_path="out.wav",
        mode="wav",
        cut_mode="accurate",
        start_time=0.0,
        end_time=5.0,
    )
    assert "-vn" in wav_cmd and "pcm_s16le" in wav_cmd

    flac_cmd = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.webm",
        output_path="out.flac",
        mode="flac",
        cut_mode="accurate",
        start_time=0.0,
        end_time=5.0,
    )
    assert "-vn" in flac_cmd and "flac" in flac_cmd


def test_analyze_media_distinguishes_mkv_and_webm(tmp_path: Path):
    payload = {"format": {"format_name": "matroska,webm", "duration": "8.0"}, "streams": []}
    for ext, expected in ((".mkv", "mkv"), (".webm", "webm")):
        sample = tmp_path / f"sample{ext}"
        sample.write_bytes(b"abc")
        with patch("downloader.media.subprocess.run") as mock_run:
            mock_run.return_value = subprocess.CompletedProcess([], 0, json.dumps(payload), "")
            report = analyze_media(str(sample), ffprobe_path="ffprobe")
        assert report["container"] == expected


def test_build_trim_command_gif_palette_and_loop():
    cmd = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.mp4",
        output_path="out.gif",
        mode="gif",
        cut_mode="accurate",
        start_time=2.0,
        end_time=7.0,
        gif_fps=15,
        gif_width=640,
    )
    assert "-an" in cmd
    assert "-loop" in cmd and cmd[cmd.index("-loop") + 1] == "0"
    vf = cmd[cmd.index("-vf") + 1]
    assert "fps=15" in vf
    assert "scale=640:-1:flags=lanczos" in vf
    assert "palettegen" in vf and "paletteuse" in vf


def test_build_trim_command_aspect_crop_pad_speed_and_audio_polish():
    cmd_crop = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.mp4",
        output_path="out.mp4",
        mode="video",
        cut_mode="fast",  # filters must force accurate re-encode
        start_time=10.0,
        end_time=30.0,
        quality="1080",
        aspect_ratio="9:16",
        aspect_mode="crop",
        fade_in_seconds=1.5,
        fade_out_seconds=2.0,
        normalize_audio=True,
        playback_speed=2.0,
    )
    assert "libx264" in cmd_crop
    vf = cmd_crop[cmd_crop.index("-vf") + 1]
    af = cmd_crop[cmd_crop.index("-af") + 1]
    assert "setpts=0.500000*PTS" in vf
    assert "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1" in vf
    assert "atempo=2" in af
    assert "afade=t=in:st=0:d=1.500" in af
    # 20s clip at 2x speed = 10s output -> fade-out starts at 8.0s
    assert "afade=t=out:st=8.000:d=2.000" in af
    assert "loudnorm=I=-16:TP=-1.5:LRA=11" in af

    cmd_pad = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.mp4",
        output_path="out.mp4",
        mode="video",
        cut_mode="accurate",
        quality="720",
        aspect_ratio="1:1",
        aspect_mode="pad",
    )
    vf_pad = cmd_pad[cmd_pad.index("-vf") + 1]
    assert "pad=720:720:(ow-iw)/2:(oh-ih)/2:color=#0D0F12,setsar=1" in vf_pad
