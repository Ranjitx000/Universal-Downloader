"""Real audio waveform (numpy + FFmpeg) and stitched timeline filmstrip (Pillow + FFmpeg)."""

from __future__ import annotations

import hashlib
import logging
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import yt_dlp
from PIL import Image, ImageOps

from .cache import Singleflight
from .config import Settings
from .media import analyze_media, get_ffmpeg_path, is_path_within
from .proxy import ProxyPool, run_with_proxy_failover
from .validation import ValidatedUrl

logger = logging.getLogger(__name__)

DEFAULT_WAVEFORM_BUCKETS = 160
DEFAULT_FRAME_COUNT = 12
DEFAULT_FRAME_WIDTH = 160
DEFAULT_FRAME_HEIGHT = 90
PREVIEW_MAX_FILE_BYTES = 35 * 1024 * 1024
PREVIEW_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def compute_waveform_peaks(pcm_bytes: bytes, *, buckets: int = DEFAULT_WAVEFORM_BUCKETS) -> list[float]:
    """Convert signed 16-bit little-endian mono PCM bytes into normalized RMS peaks [0.06..1.0]."""
    if not pcm_bytes or len(pcm_bytes) < 2 or buckets <= 0:
        return []

    usable_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
    samples = np.frombuffer(pcm_bytes[:usable_len], dtype="<i2").astype(np.float32) / 32768.0
    if samples.size == 0:
        return []

    # Pad or split evenly into `buckets` windows
    if samples.size < buckets:
        rms = np.abs(samples)
        indices = np.linspace(0, rms.size - 1, buckets).astype(int)
        values = rms[indices]
    else:
        chunks = np.array_split(samples, buckets)
        values = np.array([float(np.sqrt(np.mean(np.square(chunk)))) for chunk in chunks], dtype=np.float32)

    scale = float(np.percentile(values, 98)) if values.size else 0.0
    if scale <= 1e-6:
        scale = float(np.max(values)) if values.size else 1.0
    if scale <= 1e-6:
        return [0.06] * buckets

    normalized = np.clip(values / scale, 0.06, 1.0)
    return [round(float(v), 3) for v in normalized]


def extract_waveform_from_media(
    media_path: str | Path,
    *,
    ffmpeg_path: str,
    buckets: int = DEFAULT_WAVEFORM_BUCKETS,
    timeout: int = 60,
    ffmpeg_threads: int = 0,
) -> list[float]:
    """Decode mono 8 kHz s16le PCM via FFmpeg stdout and compute normalized waveform peaks."""
    cmd = [
        ffmpeg_path,
        "-nostdin",
        "-hide_banner",
        "-loglevel", "error",
    ]
    safe_threads = max(0, int(ffmpeg_threads))
    if safe_threads > 0:
        cmd.extend(["-threads", str(safe_threads)])
    cmd.extend([
        "-i", str(media_path),
        "-vn",
        "-ac", "1",
        "-ar", "8000",
        "-f", "s16le",
        "-",
    ])
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("Waveform FFmpeg decode failed: %s", exc)
        return []

    if res.returncode != 0 or not res.stdout:
        return []
    return compute_waveform_peaks(res.stdout, buckets=buckets)


def stitch_filmstrip_sprite(
    frame_paths: list[Path],
    output_path: str | Path,
    *,
    frame_width: int = DEFAULT_FRAME_WIDTH,
    frame_height: int = DEFAULT_FRAME_HEIGHT,
) -> int:
    """Stitch ordered frame images horizontally into one compact JPEG contact sheet."""
    valid_paths = [Path(p) for p in frame_paths if Path(p).is_file()]
    if not valid_paths:
        return 0

    sheet = Image.new("RGB", (frame_width * len(valid_paths), frame_height), (14, 20, 32))
    for idx, frame_path in enumerate(valid_paths):
        with Image.open(frame_path) as img:
            tile = ImageOps.fit(
                img.convert("RGB"),
                (frame_width, frame_height),
                method=Image.Resampling.LANCZOS,
            )
            sheet.paste(tile, (idx * frame_width, 0))

    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(dest, format="JPEG", quality=78, optimize=True)
    return len(valid_paths)


def extract_filmstrip_sprite(
    media_path: str | Path,
    output_path: str | Path,
    *,
    ffmpeg_path: str,
    duration: float,
    frame_count: int = DEFAULT_FRAME_COUNT,
    frame_width: int = DEFAULT_FRAME_WIDTH,
    frame_height: int = DEFAULT_FRAME_HEIGHT,
    timeout: int = 60,
    ffmpeg_threads: int = 0,
) -> int:
    """Extract evenly spaced frames via FFmpeg and stitch them with Pillow."""
    if duration <= 0 or frame_count <= 0:
        return 0

    fps = max(0.01, frame_count / max(1.0, float(duration)))
    safe_threads = max(0, int(ffmpeg_threads))
    with tempfile.TemporaryDirectory(prefix="rp_frames_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        vf = f"fps={fps:.6f},scale={frame_width}:{frame_height}:force_original_aspect_ratio=increase,crop={frame_width}:{frame_height}"
        cmd = [
            ffmpeg_path,
            "-y",
            "-nostdin",
            "-hide_banner",
            "-loglevel", "error",
        ]
        if safe_threads > 0:
            cmd.extend(["-threads", str(safe_threads)])
        cmd.extend([
            "-i", str(media_path),
            "-an",
            "-vf", vf,
            "-frames:v", str(frame_count),
            str(tmp_path / "frame_%03d.jpg"),
        ])
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=timeout, shell=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("Filmstrip FFmpeg extract failed: %s", exc)
            return 0

        if res.returncode != 0:
            return 0

        frames = sorted(tmp_path.glob("frame_*.jpg"))
        if not frames:
            return 0
        return stitch_filmstrip_sprite(
            frames,
            output_path,
            frame_width=frame_width,
            frame_height=frame_height,
        )


def preview_cache_key(validated_url: ValidatedUrl) -> str:
    if validated_url.platform == "youtube" and validated_url.youtube_id:
        return f"youtube:{validated_url.youtube_id}"
    digest = hashlib.sha256(validated_url.url.encode("utf-8")).hexdigest()[:24]
    return f"{validated_url.platform}:{digest}"


class TimelinePreviewStore:
    """Thread-safe TTL cache for generated waveforms and JPEG filmstrip sprites."""

    def __init__(
        self,
        preview_dir: Path,
        *,
        ttl_seconds: int = 900,
        max_entries: int = 25,
    ) -> None:
        self.preview_dir = Path(preview_dir).resolve()
        self.preview_dir.mkdir(parents=True, exist_ok=True)
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._lock = threading.RLock()
        self._by_key: dict[str, dict[str, Any]] = {}
        self._by_token: dict[str, Path] = {}

    def get(self, key: str) -> dict[str, Any] | None:
        now = time.time()
        with self._lock:
            self.evict_expired(now=now)
            entry = self._by_key.get(key)
            if not entry:
                return None
            return dict(entry["payload"])

    def put(self, key: str, payload: dict[str, Any], *, sprite_token: str | None = None, sprite_path: Path | None = None) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self.evict_expired(now=now)
            while len(self._by_key) >= self._max_entries:
                oldest_key = min(self._by_key, key=lambda k: self._by_key[k]["created_at"])
                self._remove_key(oldest_key)

            self._by_key[key] = {
                "created_at": now,
                "expires_at": now + self._ttl_seconds,
                "sprite_token": sprite_token,
                "payload": dict(payload),
            }
            if sprite_token and sprite_path is not None:
                self._by_token[sprite_token] = sprite_path.resolve()
            return dict(payload)

    def resolve_sprite(self, token: str) -> Path | None:
        now = time.time()
        with self._lock:
            self.evict_expired(now=now)
            path = self._by_token.get(token)
            if path is None:
                return None
            if is_path_within(path, self.preview_dir) and path.is_file():
                return path
            return None

    def evict_expired(self, *, now: float | None = None) -> int:
        ts = time.time() if now is None else now
        removed = 0
        with self._lock:
            expired = [k for k, v in self._by_key.items() if ts >= v["expires_at"]]
            for key in expired:
                self._remove_key(key)
                removed += 1
        return removed

    def _remove_key(self, key: str) -> None:
        entry = self._by_key.pop(key, None)
        if not entry:
            return
        token = entry.get("sprite_token")
        if token:
            path = self._by_token.pop(token, None)
            if path and is_path_within(path, self.preview_dir) and path.is_file():
                try:
                    path.unlink()
                except OSError:
                    pass


def generate_timeline_preview(
    validated_url: ValidatedUrl,
    *,
    settings: Settings,
    preview_store: TimelinePreviewStore,
    ffmpeg_threads: int | None = None,
    singleflight: Singleflight | None = None,
    proxy_pool: ProxyPool | None = None,
) -> dict[str, Any]:
    """Build (or return cached) real waveform + stitched JPEG filmstrip preview."""
    empty_response: dict[str, Any] = {
        "waveform": [],
        "waveform_source": "unavailable",
        "filmstrip_url": None,
        "frame_count": 0,
        "frame_width": DEFAULT_FRAME_WIDTH,
        "frame_height": DEFAULT_FRAME_HEIGHT,
        "duration": None,
    }

    if validated_url.platform == "spotify":
        return empty_response

    key = preview_cache_key(validated_url)
    cached = preview_store.get(key)
    if cached is not None:
        return cached

    effective_threads = settings.ffmpeg_threads if ffmpeg_threads is None else max(0, int(ffmpeg_threads))

    def _compute() -> dict[str, Any]:
        cached_inner = preview_store.get(key)
        if cached_inner is not None:
            return cached_inner

        ffmpeg_path = get_ffmpeg_path()
        if not ffmpeg_path:
            return empty_response

        with tempfile.TemporaryDirectory(prefix="rp_prev_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            out_tmpl = str(tmp_path / "preview.%(ext)s")

            # Grab a single tiny low-res stream (<= 240p) for both audio waveform & thumbnail frames.
            def _fetch_preview(proxy_url: str | None) -> bool:
                ydl_opts: dict[str, Any] = {
                    "outtmpl": out_tmpl,
                    "format": "worst[height<=240][ext=mp4]/worst[height<=240]/worst[ext=mp4]/worst",
                    "quiet": True,
                    "no_warnings": True,
                    "noplaylist": True,
                    "ffmpeg_location": ffmpeg_path,
                    "restrictfilenames": True,
                    "user_agent": settings.browser_user_agent,
                    "socket_timeout": settings.yt_dlp_socket_timeout,
                    "max_filesize": PREVIEW_MAX_FILE_BYTES,
                    "retries": 2,
                }
                if proxy_url:
                    ydl_opts["proxy"] = proxy_url

                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(validated_url.url, download=False)
                    if info and "entries" in info and info["entries"]:
                        info = info["entries"][0]
                    if not info or info.get("is_live"):
                        return False
                    raw_dur = info.get("duration")
                    if isinstance(raw_dur, (int, float)) and raw_dur > settings.max_preview_duration_seconds:
                        return False
                    ydl.download([validated_url.url])
                    return True

            try:
                should_continue = run_with_proxy_failover(
                    proxy_pool,
                    _fetch_preview,
                    max_retries=settings.proxy_max_retries,
                )
                if not should_continue:
                    return empty_response
            except Exception as exc:
                logger.warning("Timeline preview download skipped: %s", exc)
                return empty_response

            media_files = [
                p for p in tmp_path.iterdir()
                if p.is_file() and p.suffix.lower() not in {".part", ".ytdl", ".temp"}
            ]
            if not media_files:
                return empty_response

            sample_file = media_files[0]
            probe = analyze_media(str(sample_file), timeout=settings.ffprobe_timeout_seconds)
            duration = float(probe.get("duration") or (info or {}).get("duration") or 0.0)

            waveform = extract_waveform_from_media(
                sample_file,
                ffmpeg_path=ffmpeg_path,
                buckets=DEFAULT_WAVEFORM_BUCKETS,
                timeout=60,
                ffmpeg_threads=effective_threads,
            )

            sprite_token: str | None = None
            sprite_path: Path | None = None
            filmstrip_url: str | None = None
            frame_count = 0

            if duration > 0 and probe.get("video_codec") not in {None, "none"}:
                candidate_token = str(uuid.uuid4())
                candidate_path = preview_store.preview_dir / f"{candidate_token}.jpg"
                frame_count = extract_filmstrip_sprite(
                    sample_file,
                    candidate_path,
                    ffmpeg_path=ffmpeg_path,
                    duration=duration,
                    frame_count=DEFAULT_FRAME_COUNT,
                    frame_width=DEFAULT_FRAME_WIDTH,
                    frame_height=DEFAULT_FRAME_HEIGHT,
                    timeout=60,
                    ffmpeg_threads=effective_threads,
                )
                if frame_count > 0 and candidate_path.is_file():
                    sprite_token = candidate_token
                    sprite_path = candidate_path
                    filmstrip_url = f"/api/timeline_sprite/{candidate_token}"

            payload = {
                "waveform": waveform,
                "waveform_source": "ffmpeg_audio" if waveform else "unavailable",
                "filmstrip_url": filmstrip_url,
                "frame_count": frame_count,
                "frame_width": DEFAULT_FRAME_WIDTH,
                "frame_height": DEFAULT_FRAME_HEIGHT,
                "duration": round(duration, 3) if duration > 0 else None,
            }
            return preview_store.put(key, payload, sprite_token=sprite_token, sprite_path=sprite_path)

    if singleflight is not None:
        return singleflight.do(f"preview:{key}", _compute)
    return _compute()
