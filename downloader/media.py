"""FFmpeg/FFprobe discovery, media inspection, and safe clip-trimming commands."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _find_binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found

    project_root = Path(__file__).resolve().parent.parent
    candidates = [
        Path(f"/usr/bin/{name}"),
        Path(f"/usr/local/bin/{name}"),
        Path(f"/bin/{name}"),
        project_root / name,
        project_root / f"{name}.exe",
        Path.cwd() / name,
        Path.cwd() / f"{name}.exe",
    ]
    for candidate in candidates:
        if candidate.is_file() and (os.name == "nt" or os.access(candidate, os.X_OK)):
            return str(candidate)
    return None


def get_ffmpeg_path() -> str | None:
    return _find_binary("ffmpeg")


def get_ffprobe_path() -> str | None:
    return _find_binary("ffprobe")


def is_path_within(path: str | Path, base_dir: str | Path) -> bool:
    """Return True if resolved path is strictly inside resolved base_dir."""
    try:
        resolved_path = Path(path).resolve()
        resolved_base = Path(base_dir).resolve()
        return resolved_path.is_relative_to(resolved_base) and resolved_path != resolved_base
    except (OSError, ValueError):
        return False


def analyze_media(filepath: str, *, timeout: int = 15, ffprobe_path: str | None = None) -> dict[str, Any]:
    """Inspect container, codecs, duration, resolution, and file size via ffprobe."""
    report: dict[str, Any] = {
        "container": "unknown",
        "video_codec": "none",
        "audio_codec": "none",
        "duration": None,
        "width": None,
        "height": None,
        "size_bytes": None,
    }
    try:
        if os.path.isfile(filepath):
            report["size_bytes"] = os.path.getsize(filepath)
    except OSError:
        pass

    probe_exe = ffprobe_path or get_ffprobe_path()
    if not probe_exe:
        report["error"] = "FFprobe not found"
        return report

    cmd = [
        probe_exe,
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        filepath,
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
        if result.returncode != 0:
            logger.warning("FFprobe failed with code %s", result.returncode)
            report["error"] = "FFprobe inspection failed"
            return report

        data = json.loads(result.stdout or "{}")
        fmt = data.get("format") or {}
        format_name = fmt.get("format_name", "unknown")
        format_tokens = [tok.strip().lower() for tok in str(format_name).split(",") if tok.strip()]
        ext_hint = Path(filepath).suffix.lower()
        if "matroska" in format_tokens and "webm" in format_tokens:
            report["container"] = "webm" if ext_hint == ".webm" else "mkv"
        elif "gif" in format_tokens or ext_hint == ".gif":
            report["container"] = "gif"
        elif "mp4" in format_tokens:
            report["container"] = "mp4"
        elif format_tokens:
            report["container"] = format_tokens[0]
        else:
            report["container"] = "unknown"
        raw_duration = fmt.get("duration")
        if raw_duration is not None:
            try:
                report["duration"] = round(float(raw_duration), 3)
            except (TypeError, ValueError):
                pass

        for stream in data.get("streams") or []:
            codec_type = stream.get("codec_type")
            if codec_type == "video" and report["video_codec"] == "none":
                report["video_codec"] = stream.get("codec_name", "unknown")
                report["width"] = stream.get("width")
                report["height"] = stream.get("height")
            elif codec_type == "audio" and report["audio_codec"] == "none":
                report["audio_codec"] = stream.get("codec_name", "unknown")
    except subprocess.TimeoutExpired:
        logger.warning("FFprobe timed out for %s", filepath)
        report["error"] = "FFprobe timed out"
    except (OSError, ValueError) as exc:
        logger.error("FFprobe analysis error: %s", exc)
        report["error"] = "Analysis error"

    return report


def _fmt_ffmpeg_seconds(seconds: float) -> str:
    return f"{max(0.0, seconds):.3f}"


def _even(value: float) -> int:
    rounded = max(2, int(round(value)))
    return rounded if rounded % 2 == 0 else rounded + 1


def resolve_output_dimensions(
    aspect_ratio: str,
    *,
    quality: str = "720",
    mode: str = "video",
    gif_width: int = 480,
) -> tuple[int, int]:
    """Return target (width, height) for styled ASS PlayRes and crop filters."""
    if mode == "gif":
        base_short = gif_width
    else:
        base_short = 1080 if quality in {"best", "2160", "1440", "1080"} else (720 if quality == "720" else 480)

    if aspect_ratio == "9:16":
        return _even(base_short), _even(base_short * 16 / 9)
    if aspect_ratio == "1:1":
        return _even(base_short), _even(base_short)
    if aspect_ratio == "4:5":
        return _even(base_short), _even(base_short * 5 / 4)
    return _even(base_short * 16 / 9), _even(base_short)


def _build_aspect_filter(
    aspect_ratio: str,
    aspect_mode: str,
    *,
    base_short: int = 720,
    dynamic_crop_x: str | None = None,
) -> str | None:
    if aspect_ratio == "original":
        return None
    if aspect_ratio == "9:16":
        tw, th = _even(base_short), _even(base_short * 16 / 9)
    elif aspect_ratio == "1:1":
        tw, th = _even(base_short), _even(base_short)
    elif aspect_ratio == "4:5":
        tw, th = _even(base_short), _even(base_short * 5 / 4)
    else:
        return None

    if aspect_mode == "pad":
        return (
            f"scale={tw}:{th}:force_original_aspect_ratio=decrease,"
            f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=#0D0F12,setsar=1"
        )
    if dynamic_crop_x:
        return f"scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th}:x='{dynamic_crop_x}':y=0,setsar=1"
    return f"scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th},setsar=1"


def _build_video_filters(
    *,
    mode: str,
    quality: str,
    aspect_ratio: str,
    aspect_mode: str,
    playback_speed: float,
    gif_fps: int,
    gif_width: int,
    dynamic_crop_x: str | None = None,
    ass_subtitle_path: str | None = None,
) -> list[str]:
    filters: list[str] = []
    if abs(playback_speed - 1.0) > 1e-6:
        filters.append(f"setpts={1.0 / playback_speed:.6f}*PTS")

    if mode == "gif":
        ar_filter = _build_aspect_filter(
            aspect_ratio,
            aspect_mode,
            base_short=gif_width,
            dynamic_crop_x=dynamic_crop_x,
        )
        if ar_filter:
            filters.append(ar_filter)
        else:
            filters.append(f"scale={int(gif_width)}:-1:flags=lanczos")
        filters.append(
            f"fps={int(gif_fps)},split[s0][s1];"
            "[s0]palettegen=stats_mode=diff[p];"
            "[s1][p]paletteuse=dither=bayer:bayer_scale=5"
        )
    else:
        base_short = 1080 if quality in {"best", "2160", "1440", "1080"} else (720 if quality == "720" else 480)
        ar_filter = _build_aspect_filter(
            aspect_ratio,
            aspect_mode,
            base_short=base_short,
            dynamic_crop_x=dynamic_crop_x,
        )
        if ar_filter:
            filters.append(ar_filter)
        if ass_subtitle_path:
            from .captions_burner import escape_ffmpeg_ass_path

            filters.append(f"ass='{escape_ffmpeg_ass_path(ass_subtitle_path)}'")

    return filters


def _build_audio_filters(
    *,
    playback_speed: float,
    fade_in_seconds: float,
    fade_out_seconds: float,
    normalize_audio: bool,
    output_duration: float | None,
) -> list[str]:
    filters: list[str] = []
    if abs(playback_speed - 1.0) > 1e-6:
        filters.append(f"atempo={playback_speed:g}")
    if fade_in_seconds > 0:
        filters.append(f"afade=t=in:st=0:d={fade_in_seconds:.3f}")
    if fade_out_seconds > 0 and output_duration is not None and output_duration > 0.2:
        actual_fade = min(fade_out_seconds, output_duration)
        fade_start = max(0.0, output_duration - actual_fade)
        filters.append(f"afade=t=out:st={fade_start:.3f}:d={actual_fade:.3f}")
    if normalize_audio:
        filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    return filters


def build_trim_command(
    *,
    ffmpeg_path: str,
    input_path: str,
    output_path: str,
    mode: str,
    cut_mode: str,
    start_time: float | None = None,
    end_time: float | None = None,
    gif_fps: int = 12,
    gif_width: int = 480,
    quality: str = "720",
    aspect_ratio: str = "original",
    aspect_mode: str = "crop",
    fade_in_seconds: float = 0.0,
    fade_out_seconds: float = 0.0,
    normalize_audio: bool = False,
    playback_speed: float = 1.0,
    source_duration: float | None = None,
    dynamic_crop_x: str | None = None,
    ass_subtitle_path: str | None = None,
    ffmpeg_threads: int = 0,
) -> list[str]:
    """Build an FFmpeg argv list for trimming/filtering/transcoding without invoking a shell.

    Uses `-ss <start>` before `-i` combined with `-t <duration>` so output durations
    are unambiguous in both accurate re-encode and fast stream-copy modes.
    """
    cmd: list[str] = [
        ffmpeg_path,
        "-y",
        "-nostdin",
        "-hide_banner",
        "-loglevel", "error",
    ]
    safe_threads = max(0, int(ffmpeg_threads))
    if safe_threads > 0:
        cmd.extend(["-threads", str(safe_threads)])

    effective_start = 0.0 if start_time is None else max(0.0, float(start_time))
    if start_time is not None and effective_start > 0:
        cmd.extend(["-ss", _fmt_ffmpeg_seconds(effective_start)])

    cmd.extend(["-i", input_path])

    clip_duration: float | None = None
    if end_time is not None:
        clip_duration = max(0.05, float(end_time) - effective_start)
        cmd.extend(["-t", _fmt_ffmpeg_seconds(clip_duration)])
    elif source_duration is not None and source_duration > effective_start:
        clip_duration = source_duration - effective_start

    output_duration = (clip_duration / playback_speed) if (clip_duration is not None and playback_speed > 0) else None

    video_filters = (
        _build_video_filters(
            mode=mode,
            quality=quality,
            aspect_ratio=aspect_ratio,
            aspect_mode=aspect_mode,
            playback_speed=playback_speed,
            gif_fps=gif_fps,
            gif_width=gif_width,
            dynamic_crop_x=dynamic_crop_x,
            ass_subtitle_path=ass_subtitle_path,
        )
        if mode in {"video", "mkv", "webm", "gif"}
        else []
    )
    audio_filters = (
        _build_audio_filters(
            playback_speed=playback_speed,
            fade_in_seconds=fade_in_seconds,
            fade_out_seconds=fade_out_seconds,
            normalize_audio=normalize_audio,
            output_duration=output_duration,
        )
        if mode != "gif"
        else []
    )

    has_media_filters = bool(video_filters or audio_filters)
    effective_cut_mode = "accurate" if (mode == "gif" or has_media_filters) else cut_mode

    if mode == "video":
        if effective_cut_mode == "fast":
            cmd.extend([
                "-c", "copy",
                "-avoid_negative_ts", "make_zero",
                "-movflags", "+faststart",
            ])
        else:
            if video_filters:
                cmd.extend(["-vf", ",".join(video_filters)])
            if audio_filters:
                cmd.extend(["-af", ",".join(audio_filters)])
            cmd.extend([
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "22",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", "192k",
                "-avoid_negative_ts", "make_zero",
                "-movflags", "+faststart",
            ])
    elif mode == "mkv":
        if effective_cut_mode == "fast":
            cmd.extend(["-c", "copy"])
        else:
            if video_filters:
                cmd.extend(["-vf", ",".join(video_filters)])
            if audio_filters:
                cmd.extend(["-af", ",".join(audio_filters)])
            cmd.extend([
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "22",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", "192k",
            ])
    elif mode == "webm":
        if effective_cut_mode == "fast":
            cmd.extend(["-c", "copy"])
        else:
            if video_filters:
                cmd.extend(["-vf", ",".join(video_filters)])
            if audio_filters:
                cmd.extend(["-af", ",".join(audio_filters)])
            cmd.extend([
                "-c:v", "libvpx-vp9",
                "-crf", "30",
                "-b:v", "0",
                "-deadline", "realtime",
                "-cpu-used", "4",
                "-c:a", "libopus",
                "-b:a", "128k",
            ])
    elif mode == "mp3":
        cmd.append("-vn")
        if effective_cut_mode == "fast":
            cmd.extend(["-c:a", "copy"])
        else:
            if audio_filters:
                cmd.extend(["-af", ",".join(audio_filters)])
            cmd.extend(["-c:a", "libmp3lame", "-b:a", "192k", "-ar", "44100"])
    elif mode == "m4a":
        cmd.append("-vn")
        if effective_cut_mode == "fast":
            cmd.extend([
                "-c:a", "copy",
                "-avoid_negative_ts", "make_zero",
                "-movflags", "+faststart",
            ])
        else:
            if audio_filters:
                cmd.extend(["-af", ",".join(audio_filters)])
            cmd.extend(["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"])
    elif mode == "wav":
        cmd.append("-vn")
        if effective_cut_mode == "fast":
            cmd.extend(["-c:a", "copy"])
        else:
            if audio_filters:
                cmd.extend(["-af", ",".join(audio_filters)])
            cmd.extend(["-c:a", "pcm_s16le", "-ar", "44100"])
    elif mode == "gif":
        cmd.extend(["-an", "-vf", ",".join(video_filters), "-loop", "0"])
    elif mode == "flac":
        cmd.append("-vn")
        if effective_cut_mode == "fast":
            cmd.extend(["-c:a", "copy"])
        else:
            if audio_filters:
                cmd.extend(["-af", ",".join(audio_filters)])
            cmd.extend(["-c:a", "flac"])
    else:
        raise ValueError(f"Unsupported output mode: {mode}")

    if safe_threads > 0 and effective_cut_mode != "fast":
        cmd.extend(["-threads", str(safe_threads)])

    cmd.append(output_path)
    return cmd


def build_remux_command(
    *,
    ffmpeg_path: str,
    input_path: str,
    output_path: str,
    reencode: bool = False,
    ffmpeg_threads: int = 0,
) -> list[str]:
    """Build an FFmpeg command to normalize a video container to MP4."""
    cmd = [
        ffmpeg_path,
        "-y",
        "-nostdin",
        "-hide_banner",
        "-loglevel", "error",
    ]
    safe_threads = max(0, int(ffmpeg_threads))
    if safe_threads > 0:
        cmd.extend(["-threads", str(safe_threads)])
    cmd.extend(["-i", input_path])
    if reencode:
        cmd.extend([
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "22",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "192k",
            "-movflags", "+faststart",
        ])
        if safe_threads > 0:
            cmd.extend(["-threads", str(safe_threads)])
    else:
        cmd.extend([
            "-c:v", "copy",
            "-c:a", "copy",
            "-movflags", "+faststart",
        ])
    cmd.append(output_path)
    return cmd


def run_ffmpeg_command(cmd: list[str], *, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    """Execute an FFmpeg command safely with shell=False and a hard timeout."""
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
    )


def trim_media(
    *,
    ffmpeg_path: str,
    input_path: str,
    output_path: str,
    mode: str,
    cut_mode: str,
    start_time: float | None,
    end_time: float | None,
    timeout: int = 300,
    gif_fps: int = 12,
    gif_width: int = 480,
    quality: str = "720",
    aspect_ratio: str = "original",
    aspect_mode: str = "crop",
    fade_in_seconds: float = 0.0,
    fade_out_seconds: float = 0.0,
    normalize_audio: bool = False,
    playback_speed: float = 1.0,
    source_duration: float | None = None,
    dynamic_crop_x: str | None = None,
    ass_subtitle_path: str | None = None,
    ffmpeg_threads: int = 0,
) -> str:
    """Trim media file, falling back from fast copy to accurate re-encode if needed.

    Returns the cut mode actually applied: `'fast'`, `'accurate'`, or `'accurate_fallback'`.
    """
    has_filters = (
        (mode != "gif" and aspect_ratio != "original")
        or (mode == "gif" and aspect_ratio != "original")
        or (mode != "gif" and (fade_in_seconds > 0 or fade_out_seconds > 0 or normalize_audio))
        or abs(playback_speed - 1.0) > 1e-6
        or bool(dynamic_crop_x)
        or bool(ass_subtitle_path)
    )
    effective_cut_mode = "accurate" if (mode == "gif" or has_filters) else cut_mode
    filter_kwargs = dict(
        gif_fps=gif_fps,
        gif_width=gif_width,
        quality=quality,
        aspect_ratio=aspect_ratio,
        aspect_mode=aspect_mode,
        fade_in_seconds=fade_in_seconds,
        fade_out_seconds=fade_out_seconds,
        normalize_audio=normalize_audio,
        playback_speed=playback_speed,
        source_duration=source_duration,
        dynamic_crop_x=dynamic_crop_x,
        ass_subtitle_path=ass_subtitle_path,
        ffmpeg_threads=ffmpeg_threads,
    )
    primary_cmd = build_trim_command(
        ffmpeg_path=ffmpeg_path,
        input_path=input_path,
        output_path=output_path,
        mode=mode,
        cut_mode=effective_cut_mode,
        start_time=start_time,
        end_time=end_time,
        **filter_kwargs,
    )
    res = run_ffmpeg_command(primary_cmd, timeout=timeout)
    if res.returncode == 0 and os.path.isfile(output_path) and os.path.getsize(output_path) > 0:
        return effective_cut_mode

    if effective_cut_mode == "fast":
        logger.info("Fast stream copy failed; falling back to accurate re-encode.")
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
            except OSError:
                pass
        fallback_cmd = build_trim_command(
            ffmpeg_path=ffmpeg_path,
            input_path=input_path,
            output_path=output_path,
            mode=mode,
            cut_mode="accurate",
            start_time=start_time,
            end_time=end_time,
            **filter_kwargs,
        )
        fb_res = run_ffmpeg_command(fallback_cmd, timeout=timeout)
        if fb_res.returncode == 0 and os.path.isfile(output_path) and os.path.getsize(output_path) > 0:
            return "accurate_fallback"
        stderr_tail = (fb_res.stderr or "")[-400:]
        raise RuntimeError(f"FFmpeg trim fallback failed: {stderr_tail}")

    stderr_tail = (res.stderr or "")[-400:]
    raise RuntimeError(f"FFmpeg trim failed: {stderr_tail}")


def ensure_mp4_container(
    *,
    ffmpeg_path: str,
    input_path: str,
    output_path: str,
    timeout: int = 300,
    ffmpeg_threads: int = 0,
) -> None:
    """Remux a video file to MP4 with faststart, re-encoding if stream copy fails."""
    copy_cmd = build_remux_command(
        ffmpeg_path=ffmpeg_path,
        input_path=input_path,
        output_path=output_path,
        reencode=False,
        ffmpeg_threads=ffmpeg_threads,
    )
    res = run_ffmpeg_command(copy_cmd, timeout=timeout)
    if res.returncode == 0 and os.path.isfile(output_path) and os.path.getsize(output_path) > 0:
        return

    logger.info("MP4 remux failed; re-encoding to H.264/AAC.")
    if os.path.exists(output_path):
        try:
            os.remove(output_path)
        except OSError:
            pass
    reencode_cmd = build_remux_command(
        ffmpeg_path=ffmpeg_path,
        input_path=input_path,
        output_path=output_path,
        reencode=True,
        ffmpeg_threads=ffmpeg_threads,
    )
    re_res = run_ffmpeg_command(reencode_cmd, timeout=timeout)
    if re_res.returncode != 0 or not os.path.isfile(output_path):
        stderr_tail = (re_res.stderr or "")[-400:]
        raise RuntimeError(f"FFmpeg container normalization failed: {stderr_tail}")
