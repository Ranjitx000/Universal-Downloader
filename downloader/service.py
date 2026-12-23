"""Core orchestration service for metadata inspection, downloads, and trimming."""

from __future__ import annotations

import base64
import logging
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import yt_dlp

from .browser import extract_cookies_with_browser, is_playwright_available
from .cache import Singleflight, TTLCache
from .captions_burner import build_styled_ass_file
from .config import Settings
from .job_store import JobStore
from .media import (
    analyze_media,
    ensure_mp4_container,
    get_ffmpeg_path,
    get_ffprobe_path,
    is_path_within,
    resolve_output_dimensions,
    trim_media,
)
from .providers import (
    build_youtube_extractor_args,
    build_ytdlp_options,
    detect_js_runtime,
    fetch_spotify_metadata,
    is_curl_cffi_available,
    is_youtube_url,
    resolve_impersonate_target,
    sanitize_provider_error,
)
from .proxy import ProxyPool, is_bot_challenge_error, run_with_proxy_failover
from .reaper import CleanupReaper
from .smart_crop import compute_smart_crop_expression
from .subtitles import (
    download_subtitle_content,
    extract_subtitle_tracks,
    parse_subtitle_cues,
    validate_subtitle_format,
    validate_subtitle_lang,
)
from .timeline_assets import TimelinePreviewStore, generate_timeline_preview, preview_cache_key
from .validation import (
    DownloadSpec,
    SUPPORTED_MODES,
    VIDEO_MODES,
    ValidatedUrl,
    ValidationError,
    validate_trim_range,
)

logger = logging.getLogger(__name__)

# Download full file before local FFmpeg accurate re-encode for sources up to 30 min.
LONG_VIDEO_RANGE_THRESHOLD_SECONDS = 1800


def _collect_job_files(download_dir: Path, job_id: str) -> list[Path]:
    if not download_dir.exists():
        return []
    matches: list[Path] = []
    for entry in download_dir.iterdir():
        if entry.is_file() and entry.name.startswith(job_id):
            matches.append(entry)
    return matches


def _find_output_file(download_dir: Path, prefix: str, expected_ext: str) -> Path | None:
    direct = download_dir / f"{prefix}{expected_ext}"
    if direct.is_file():
        return direct
    for candidate in _collect_job_files(download_dir, prefix):
        if candidate.suffix.lower() == expected_ext.lower():
            return candidate
    # Fallback to any non-temp file produced with this prefix
    for candidate in _collect_job_files(download_dir, prefix):
        if candidate.suffix.lower() not in {".part", ".ytdl", ".temp"}:
            return candidate
    return None


def _remove_files(paths: list[Path], base_dir: Path, *, keep: Path | None = None) -> None:
    keep_resolved = keep.resolve() if keep else None
    for path in paths:
        try:
            resolved = path.resolve()
            if keep_resolved and resolved == keep_resolved:
                continue
            if is_path_within(resolved, base_dir) and resolved.is_file():
                resolved.unlink()
        except OSError as exc:
            logger.warning("Could not delete temp file %s: %s", path.name, exc)


def _format_duration_label(seconds: float | int | None) -> str | None:
    if seconds is None:
        return None
    total = int(round(float(seconds)))
    if total < 0:
        return None
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


class MediaService:
    """Coordinates metadata lookups, background download/trim jobs, and cleanup."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.settings.download_dir.mkdir(parents=True, exist_ok=True)
        self.job_store = JobStore(
            ttl_seconds=settings.job_ttl_seconds,
            file_ttl_seconds=settings.file_ttl_seconds,
            max_jobs=settings.max_jobs_stored,
            max_pending_jobs=settings.max_pending_jobs,
        )
        self.preview_store = TimelinePreviewStore(
            settings.download_dir / "previews",
            ttl_seconds=settings.file_ttl_seconds,
            max_entries=25,
        )
        self.info_cache = TTLCache(
            ttl_seconds=settings.info_cache_ttl_seconds,
            max_entries=256,
        )
        self.subtitle_tracks_cache = TTLCache(
            ttl_seconds=settings.subtitle_cache_ttl_seconds,
            max_entries=256,
        )
        self.subtitle_content_cache = TTLCache(
            ttl_seconds=settings.subtitle_cache_ttl_seconds,
            max_entries=128,
        )
        self.singleflight = Singleflight()
        self.executor = ThreadPoolExecutor(
            max_workers=settings.max_workers,
            thread_name_prefix="media-worker",
        )
        self.preview_executor = ThreadPoolExecutor(
            max_workers=settings.max_preview_workers,
            thread_name_prefix="preview-worker",
        )
        self.reaper = CleanupReaper(
            job_store=self.job_store,
            download_dir=settings.download_dir,
            file_ttl_seconds=settings.file_ttl_seconds,
            interval_seconds=settings.reaper_interval_seconds,
        )
        self.proxy_pool = ProxyPool.from_settings(settings)
        self._configured_cookiefile = self._resolve_configured_cookiefile(settings)
        if settings.start_reaper:
            self.reaper.start()

    @staticmethod
    def _resolve_configured_cookiefile(settings: Settings) -> str | None:
        if settings.ytdlp_cookiefile:
            candidate = Path(settings.ytdlp_cookiefile)
            if candidate.is_file():
                return str(candidate)
            logger.warning("Configured YTDLP_COOKIEFILE does not exist: %s", candidate)

        if settings.ytdlp_cookies_b64:
            try:
                decoded = base64.b64decode(settings.ytdlp_cookies_b64, validate=True)
                target = settings.download_dir / ".ytdlp_cookies.txt"
                target.write_bytes(decoded)
                return str(target)
            except Exception as exc:
                logger.warning("Invalid YTDLP_COOKIES_B64 value; ignoring: %s", exc)
        return None

    def get_health(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "ffmpeg": get_ffmpeg_path() is not None,
            "ffprobe": get_ffprobe_path() is not None,
            "headless_browser": self.settings.headless_browser_enabled and is_playwright_available(),
            "cookiefile_configured": self._configured_cookiefile is not None,
            "js_runtime": detect_js_runtime(self.settings.ytdlp_js_runtime),
            "curl_cffi_available": is_curl_cffi_available(),
            "pot_provider_configured": bool(self.settings.ytdlp_pot_base_url),
            "player_client_profiles": list(self.settings.ytdlp_player_client_profiles),
            "proxies": self.proxy_pool.status_summary(),
            "active_jobs": self.job_store.active_count(),
            "limits": {
                "max_clip_duration_seconds": self.settings.max_clip_duration_seconds,
                "max_gif_duration_seconds": self.settings.max_gif_duration_seconds,
                "max_full_download_seconds": self.settings.max_full_download_seconds,
                "max_file_size_mb": self.settings.max_file_size_bytes // (1024 * 1024),
                "file_ttl_seconds": self.settings.file_ttl_seconds,
            },
        }

    def _extract_with_ytdlp(
        self,
        url: str,
        base_opts: dict[str, Any],
        *,
        download: bool = False,
        browser_fallback_url: str | None = None,
    ) -> dict[str, Any] | None:
        """Execute yt-dlp with proxy rotation, multi-client fallback, JS runtime, and browser cookies."""
        js_runtime = detect_js_runtime(self.settings.ytdlp_js_runtime)
        impersonate_target = resolve_impersonate_target(self.settings.ytdlp_impersonate)

        def _attempt(
            proxy_url: str | None,
            *,
            cookiefile: str | None = None,
            player_clients: str | None = None,
        ) -> dict[str, Any] | None:
            opts = dict(base_opts)
            opts.setdefault("user_agent", self.settings.browser_user_agent)
            if proxy_url:
                opts["proxy"] = proxy_url
            effective_cookiefile = cookiefile or self._configured_cookiefile
            if effective_cookiefile:
                opts["cookiefile"] = effective_cookiefile
            if js_runtime:
                opts.setdefault("js_runtimes", {js_runtime: {}})
                opts.setdefault("remote_components", ["ejs:github"])
            if impersonate_target is not None:
                opts.setdefault("impersonate", impersonate_target)
            if is_youtube_url(url):
                extra_args = build_youtube_extractor_args(
                    self.settings,
                    player_clients=player_clients,
                )
                if extra_args:
                    merged_args = dict(opts.get("extractor_args") or {})
                    for key, value in extra_args.items():
                        merged_args[key] = value
                    opts["extractor_args"] = merged_args
            with yt_dlp.YoutubeDL(opts) as ydl:
                extracted = ydl.extract_info(url, download=download)
                if extracted and "entries" in extracted and extracted["entries"]:
                    extracted = extracted["entries"][0]
                return extracted

        profiles = (
            self.settings.ytdlp_player_client_profiles
            if is_youtube_url(url) and self.settings.ytdlp_player_client_profiles
            else ("default",)
        )
        last_exc: Exception | None = None

        for idx, profile in enumerate(profiles):
            try:
                return run_with_proxy_failover(
                    self.proxy_pool,
                    lambda proxy_url, p=profile: _attempt(proxy_url, player_clients=p),
                    max_retries=self.settings.proxy_max_retries,
                )
            except Exception as exc:
                last_exc = exc
                if not is_bot_challenge_error(exc):
                    raise
                if idx + 1 < len(profiles):
                    logger.info(
                        "YouTube bot challenge on profile '%s'; trying fallback player_client '%s'",
                        profile,
                        profiles[idx + 1],
                    )

        assert last_exc is not None
        if not self.settings.headless_browser_enabled or not is_bot_challenge_error(last_exc):
            raise last_exc

        target = browser_fallback_url or url
        proxy_url = self.proxy_pool.acquire() if self.proxy_pool.has_proxies else None
        cookie_path = extract_cookies_with_browser(
            target,
            settings=self.settings,
            proxy_url=proxy_url,
        )
        if cookie_path is None:
            raise last_exc
        try:
            return _attempt(proxy_url, cookiefile=str(cookie_path), player_clients=profiles[-1])
        finally:
            try:
                cookie_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _normalize_info(self, info: dict[str, Any], validated_url: ValidatedUrl) -> dict[str, Any]:
        duration = info.get("duration")
        duration_float = float(duration) if isinstance(duration, (int, float)) else None
        thumb = info.get("thumbnail") or ""
        if not str(thumb).startswith(("https://", "http://")):
            thumb = ""

        # Collect available heights so UI can highlight best match
        heights: set[int] = set()
        for fmt in info.get("formats") or []:
            h = fmt.get("height")
            if isinstance(h, int) and h > 0:
                heights.add(h)
        available_qualities = [
            str(q) for q in (2160, 1440, 1080, 720, 480, 360) if not heights or any(h >= q for h in heights)
        ]
        if not available_qualities:
            available_qualities = ["720", "360"]
        available_qualities.insert(0, "best")

        raw_chapters = info.get("chapters") or []
        chapters: list[dict[str, Any]] = []
        if isinstance(raw_chapters, list):
            for ch in raw_chapters[:100]:
                if not isinstance(ch, dict):
                    continue
                cs = ch.get("start_time")
                ce = ch.get("end_time")
                if not isinstance(cs, (int, float)) or not isinstance(ce, (int, float)):
                    continue
                if ce <= cs or cs < 0:
                    continue
                chapters.append({
                    "title": str(ch.get("title") or f"Chapter {len(chapters) + 1}")[:120],
                    "start_time": round(float(cs), 3),
                    "end_time": round(float(ce), 3),
                })

        subtitle_tracks = extract_subtitle_tracks(info)

        return {
            "title": info.get("title") or "Untitled Media",
            "thumbnail": thumb,
            "uploader": info.get("uploader") or info.get("channel") or "",
            "view_count": info.get("view_count"),
            "duration": duration_float,
            "duration_string": info.get("duration_string") or _format_duration_label(duration_float),
            "platform": validated_url.platform,
            "youtube_id": validated_url.youtube_id or info.get("id") if validated_url.platform == "youtube" else None,
            "is_live": bool(info.get("is_live")),
            "available_qualities": available_qualities,
            "chapters": chapters,
            "subtitle_tracks": subtitle_tracks,
        }

    def fetch_info(self, validated_url: ValidatedUrl) -> dict[str, Any]:
        """Fetch sanitized metadata without downloading media (TTL-cached + coalesced)."""
        cache_key = preview_cache_key(validated_url)
        cached = self.info_cache.get(cache_key)
        if cached is not None:
            return cached

        def _load() -> dict[str, Any]:
            cached_inner = self.info_cache.get(cache_key)
            if cached_inner is not None:
                return cached_inner

            if validated_url.platform == "spotify":
                spotify_kwargs: dict[str, Any] = {"settings": self.settings}
                if self.proxy_pool.has_proxies:
                    spotify_kwargs["proxy_pool"] = self.proxy_pool
                meta = fetch_spotify_metadata(validated_url.url, **spotify_kwargs)
                if not meta:
                    raise RuntimeError("Could not resolve metadata for that Spotify link.")
                display_title = (
                    f"{meta['track']} - {meta['artist']}" if meta.get("artist") else meta["track"]
                )
                result = {
                    "title": display_title,
                    "thumbnail": meta.get("thumbnail", ""),
                    "uploader": meta.get("artist", ""),
                    "view_count": None,
                    "duration": None,
                    "duration_string": "Audio",
                    "platform": "spotify",
                    "youtube_id": None,
                    "is_live": False,
                    "available_qualities": [],
                    "chapters": [],
                    "subtitle_tracks": [],
                }
                self.info_cache.set(cache_key, result)
                return result

            ydl_opts = {
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "skip_download": True,
                "socket_timeout": self.settings.yt_dlp_socket_timeout,
            }
            info = self._extract_with_ytdlp(validated_url.url, ydl_opts, download=False)
            if not info:
                raise RuntimeError("No media metadata found.")

            result = self._normalize_info(info, validated_url)
            self.info_cache.set(cache_key, result)
            self.subtitle_tracks_cache.set(cache_key, result["subtitle_tracks"])
            return result

        return self.singleflight.do(f"info:{cache_key}", _load)

    def fetch_timeline_preview(self, validated_url: ValidatedUrl) -> dict[str, Any]:
        """Generate or retrieve cached waveform/filmstrip using a dedicated bulkhead pool."""
        preview_kwargs: dict[str, Any] = {
            "settings": self.settings,
            "preview_store": self.preview_store,
            "ffmpeg_threads": self.settings.ffmpeg_threads,
        }
        if self.proxy_pool.has_proxies:
            preview_kwargs["proxy_pool"] = self.proxy_pool

        if validated_url.platform == "spotify":
            return generate_timeline_preview(validated_url, **preview_kwargs)

        key = preview_cache_key(validated_url)
        cached = self.preview_store.get(key)
        if cached is not None:
            return cached

        def _compute_in_pool() -> dict[str, Any]:
            cached_inner = self.preview_store.get(key)
            if cached_inner is not None:
                return cached_inner
            future = self.preview_executor.submit(
                generate_timeline_preview,
                validated_url,
                **preview_kwargs,
            )
            return future.result()

        return self.singleflight.do(f"preview:{key}", _compute_in_pool)

    def resolve_timeline_sprite(self, token: str) -> Path | None:
        return self.preview_store.resolve_sprite(token)

    def _get_subtitle_content(
        self,
        validated_url: ValidatedUrl,
        *,
        lang: str,
        fmt: str,
        auto: bool | None = None,
    ) -> tuple[str, str, str, bool]:
        auto_tag = "auto" if auto is True else ("manual" if auto is False else "any")
        cache_key = f"{preview_cache_key(validated_url)}|{lang}|{fmt}|{auto_tag}"
        cached = self.subtitle_content_cache.get(cache_key)
        if cached is not None:
            return tuple(cached)

        def _load() -> tuple[str, str, str, bool]:
            cached_inner = self.subtitle_content_cache.get(cache_key)
            if cached_inner is not None:
                return tuple(cached_inner)
            sub_kwargs: dict[str, Any] = {
                "lang": lang,
                "fmt": fmt,
                "settings": self.settings,
                "auto": auto,
            }
            if self.proxy_pool.has_proxies:
                sub_kwargs["proxy_pool"] = self.proxy_pool
            result = download_subtitle_content(validated_url.url, **sub_kwargs)
            self.subtitle_content_cache.set(cache_key, result)
            return result

        return self.singleflight.do(f"sub:{cache_key}", _load)

    def fetch_subtitle_tracks(self, validated_url: ValidatedUrl) -> list[dict[str, Any]]:
        """List available manual and automatic subtitle tracks for a public URL."""
        if validated_url.platform == "spotify":
            return []
        cache_key = preview_cache_key(validated_url)
        cached = self.subtitle_tracks_cache.get(cache_key)
        if cached is not None:
            return cached
        cached_info = self.info_cache.get(cache_key)
        if cached_info is not None and isinstance(cached_info.get("subtitle_tracks"), list):
            tracks = cached_info["subtitle_tracks"]
            self.subtitle_tracks_cache.set(cache_key, tracks)
            return tracks

        def _load() -> list[dict[str, Any]]:
            cached_inner = self.subtitle_tracks_cache.get(cache_key)
            if cached_inner is not None:
                return cached_inner
            ydl_opts = {
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "skip_download": True,
                "socket_timeout": self.settings.yt_dlp_socket_timeout,
            }
            info = self._extract_with_ytdlp(validated_url.url, ydl_opts, download=False)
            tracks = extract_subtitle_tracks(info or {})
            self.subtitle_tracks_cache.set(cache_key, tracks)
            return tracks

        return self.singleflight.do(f"subtracks:{cache_key}", _load)

    def fetch_transcript(
        self,
        validated_url: ValidatedUrl,
        *,
        lang: str = "en",
        auto: bool | None = None,
    ) -> dict[str, Any]:
        """Download and parse captions into timestamped cues for keyword search."""
        if validated_url.platform == "spotify":
            raise ValidationError("Transcripts are not supported for Spotify links.")
        safe_lang = validate_subtitle_lang(lang)
        title, actual_lang, text, used_auto = self._get_subtitle_content(
            validated_url,
            lang=safe_lang,
            fmt="vtt",
            auto=auto,
        )
        cues = parse_subtitle_cues(text)
        return {
            "title": title,
            "lang": actual_lang,
            "auto": used_auto,
            "cues": cues,
        }

    def fetch_subtitle_file(
        self,
        validated_url: ValidatedUrl,
        *,
        lang: str = "en",
        fmt: str = "srt",
        auto: bool | None = None,
    ) -> tuple[str, str, str, str]:
        """Return (title, lang, fmt, subtitle_text) for direct download."""
        if validated_url.platform == "spotify":
            raise ValidationError("Subtitles are not supported for Spotify links.")
        safe_lang = validate_subtitle_lang(lang)
        safe_fmt = validate_subtitle_format(fmt)
        title, actual_lang, text, _used_auto = self._get_subtitle_content(
            validated_url,
            lang=safe_lang,
            fmt=safe_fmt,
            auto=auto,
        )
        return title, actual_lang, safe_fmt, text

    def enqueue_download(self, spec: DownloadSpec, *, submit_async: bool = True) -> dict[str, Any]:
        """Register a job in JobStore and submit it to the worker pool."""
        job_id = str(uuid.uuid4())
        initial_record = {
            "status": "pending",
            "progress": 2,
            "stage_message": "Queued...",
            "url": spec.validated_url.url,
            "platform": spec.validated_url.platform,
            "youtube_id": spec.validated_url.youtube_id,
            "mode": spec.mode,
            "extension": spec.extension,
            "mimetype": spec.mimetype,
            "quality": spec.quality,
            "cut_mode": spec.cut_mode,
            "cut_mode_used": None,
            "gif_fps": spec.gif_fps if spec.mode == "gif" else None,
            "gif_width": spec.gif_width if spec.mode == "gif" else None,
            "aspect_ratio": spec.aspect_ratio,
            "aspect_mode": spec.aspect_mode,
            "fade_in_seconds": spec.fade_in_seconds,
            "fade_out_seconds": spec.fade_out_seconds,
            "normalize_audio": spec.normalize_audio,
            "playback_speed": spec.playback_speed,
            "smart_crop": spec.smart_crop,
            "smart_crop_used": None,
            "burn_captions": spec.burn_captions,
            "captions_burned": False,
            "caption_lang": spec.caption_lang if spec.burn_captions else None,
            "caption_style": spec.caption_style if spec.burn_captions else None,
            "start_time": spec.start_time,
            "end_time": spec.end_time,
            "is_trimmed": spec.is_trimmed,
            "title": None,
            "thumbnail": "",
            "filename": None,
            "health": None,
            "error": None,
        }
        snapshot = self.job_store.create(job_id, initial_record)
        if submit_async:
            self.executor.submit(self.run_job, job_id, spec)
        return snapshot

    def get_public_job(self, job_id: str) -> dict[str, Any] | None:
        """Return job status dict without exposing internal server filesystem paths."""
        job = self.job_store.get(job_id)
        if job is None:
            return None
        job.pop("filename", None)
        queue_pos = self.job_store.queue_position(job_id)
        job["queue_position"] = queue_pos
        if job.get("status") == "pending" and queue_pos > 1:
            job["stage_message"] = f"Waiting in queue (#{queue_pos})..."
        return job

    def resolve_download_file(self, job_id: str) -> tuple[Path, str, str, dict[str, Any]] | None:
        """Return (path, extension, mimetype, job_snapshot) if ready and safely inside download_dir."""
        job = self.job_store.get(job_id)
        if not job or job.get("status") != "completed":
            return None
        raw_path = job.get("filename")
        if not raw_path:
            return None
        file_path = Path(raw_path).resolve()
        if not is_path_within(file_path, self.settings.download_dir) or not file_path.is_file():
            return None
        ext = job.get("extension") or SUPPORTED_MODES.get(job.get("mode", "video"), (".mp4", "video/mp4"))[0]
        mimetype = job.get("mimetype") or SUPPORTED_MODES.get(job.get("mode", "video"), (".mp4", "video/mp4"))[1]
        return file_path, ext, mimetype, job

    def schedule_file_cleanup(self, job_id: str, file_path: Path, delay_seconds: float = 5.0) -> None:
        """Optionally delete a file shortly after streaming when DELETE_AFTER_DOWNLOAD is enabled."""
        if not self.settings.delete_after_download:
            return

        def _cleanup() -> None:
            self.job_store.delete(job_id)
            _remove_files([file_path], self.settings.download_dir)

        timer = threading.Timer(delay_seconds, _cleanup)
        timer.daemon = True
        timer.start()

    def run_job(self, job_id: str, spec: DownloadSpec) -> None:
        """Execute download, optional trimming, container check, and FFprobe health report."""
        logger.info(
            "Starting job %s platform=%s mode=%s quality=%s trim=%s..%s cut_mode=%s",
            job_id,
            spec.validated_url.platform,
            spec.mode,
            spec.quality,
            spec.start_time,
            spec.end_time,
            spec.cut_mode,
        )
        download_dir = self.settings.download_dir
        final_file: Path | None = None
        target_url = spec.validated_url.url
        search_query: str | None = None
        mode = spec.mode
        extension = spec.extension
        mimetype = spec.mimetype

        try:
            ffmpeg_path = get_ffmpeg_path()
            if not ffmpeg_path:
                raise RuntimeError("FFmpeg is not installed on the server.")

            # 1. Resolve Spotify metadata into a YouTube search query
            if spec.validated_url.platform == "spotify":
                self.job_store.update(
                    job_id,
                    status="resolving_metadata",
                    progress=10,
                    stage_message="Resolving Spotify track metadata...",
                )
                spotify_kwargs: dict[str, Any] = {"settings": self.settings}
                if self.proxy_pool.has_proxies:
                    spotify_kwargs["proxy_pool"] = self.proxy_pool
                spotify_meta = fetch_spotify_metadata(target_url, **spotify_kwargs)
                if not spotify_meta:
                    raise ValidationError("Could not resolve metadata for that Spotify URL.")
                artist = spotify_meta.get("artist", "")
                track = spotify_meta.get("track", "")
                search_query = f"{artist} - {track} Official Audio".strip(" -")
                target_url = f"ytsearch1:{search_query}"
                # Persist resolved audio mode/extension/mimetype so /api/file serves the right type!
                if mode in VIDEO_MODES:
                    mode = "mp3"
                extension, mimetype = SUPPORTED_MODES[mode]
                display_title = f"{track} - {artist}" if artist else track
                self.job_store.update(
                    job_id,
                    mode=mode,
                    extension=extension,
                    mimetype=mimetype,
                    title=display_title,
                    thumbnail=spotify_meta.get("thumbnail", ""),
                )

            # 2. Pre-flight probe for duration / live stream safety when not Spotify search
            probe_duration: float | None = None
            if spec.validated_url.platform != "spotify":
                self.job_store.update(
                    job_id,
                    status="resolving_metadata",
                    progress=8,
                    stage_message="Checking media details...",
                )
                info_key = preview_cache_key(spec.validated_url)
                meta = self.info_cache.get(info_key)
                if meta is None:
                    info_opts = {
                        "quiet": True,
                        "no_warnings": True,
                        "noplaylist": True,
                        "skip_download": True,
                        "socket_timeout": self.settings.yt_dlp_socket_timeout,
                    }
                    raw_meta = self._extract_with_ytdlp(target_url, info_opts, download=False)
                    if raw_meta:
                        meta = self._normalize_info(raw_meta, spec.validated_url)
                        self.info_cache.set(info_key, meta)
                        self.subtitle_tracks_cache.set(info_key, meta["subtitle_tracks"])
                if meta:
                    if meta.get("is_live"):
                        raise ValidationError("Live streams cannot be trimmed or downloaded.")
                    raw_dur = meta.get("duration")
                    if isinstance(raw_dur, (int, float)) and raw_dur > 0:
                        probe_duration = float(raw_dur)
                    thumb = meta.get("thumbnail") or ""
                    if not str(thumb).startswith(("https://", "http://")):
                        thumb = ""
                    self.job_store.update(
                        job_id,
                        title=meta.get("title") or "Untitled Media",
                        thumbnail=thumb,
                    )
                    if spec.is_trimmed:
                        effective_max = (
                            self.settings.max_gif_duration_seconds
                            if mode == "gif"
                            else self.settings.max_clip_duration_seconds
                        )
                        start_validated, end_validated = validate_trim_range(
                            spec.start_time,
                            spec.end_time,
                            max_clip_duration=effective_max,
                            total_duration=probe_duration,
                        )
                        start_time, end_time = start_validated, end_validated
                    elif mode == "gif":
                        if (
                            probe_duration is not None
                            and probe_duration > self.settings.max_gif_duration_seconds
                        ):
                            raise ValidationError(
                                f"GIF clips are limited to {self.settings.max_gif_duration_seconds}s. "
                                "Please set shorter IN/OUT timestamps."
                            )
                        start_time, end_time = None, None
                    else:
                        if (
                            probe_duration is not None
                            and probe_duration > self.settings.max_full_download_seconds
                        ):
                            raise ValidationError(
                                "This video exceeds the maximum full-download duration limit. "
                                "Please select a shorter clip range."
                            )
                        start_time, end_time = None, None
                else:
                    start_time, end_time = spec.start_time, spec.end_time
            else:
                start_time, end_time = None, None

            # 3. Download (with optional yt-dlp range optimization)
            self.job_store.update(
                job_id,
                status="downloading",
                progress=15,
                stage_message="Downloading media...",
                start_time=start_time,
                end_time=end_time,
            )

            last_progress_push = 0.0

            def progress_hook(data: dict[str, Any]) -> None:
                nonlocal last_progress_push
                if data.get("status") != "downloading":
                    return
                now = time.monotonic()
                if now - last_progress_push < 0.4:
                    return
                last_progress_push = now
                downloaded = data.get("downloaded_bytes") or 0
                total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
                if total > 0:
                    pct = 15 + int(min(1.0, downloaded / total) * (45 if spec.is_trimmed else 70))
                    self.job_store.update(job_id, progress=pct)

            use_range_download = False
            force_keyframes_during_dl = False
            download_range: tuple[float, float] | None = None
            if spec.is_trimmed and spec.validated_url.platform == "youtube":
                eff_start = 0.0 if start_time is None else start_time
                eff_end = end_time if end_time is not None else probe_duration
                if eff_end is not None and eff_end > eff_start:
                    if spec.cut_mode == "fast":
                        use_range_download = True
                        download_range = (eff_start, eff_end)
                    elif probe_duration and probe_duration > LONG_VIDEO_RANGE_THRESHOLD_SECONDS:
                        use_range_download = True
                        force_keyframes_during_dl = True
                        download_range = (eff_start, eff_end)

            needs_ffmpeg_pass = spec.is_trimmed or mode == "gif" or spec.has_filters
            source_prefix = f"{job_id}_src" if needs_ffmpeg_pass else job_id
            output_tmpl = str(download_dir / f"{source_prefix}.%(ext)s")
            # For trimmed/filtered/GIF downloads, let FFmpeg handle the final transcode once.
            extract_during_dl = not needs_ffmpeg_pass

            source_ext = ".mp4" if mode == "gif" else extension
            info = None
            range_download_succeeded = False
            if use_range_download and download_range is not None:
                try:
                    range_opts = build_ytdlp_options(
                        output_template=output_tmpl,
                        ffmpeg_path=ffmpeg_path,
                        mode=mode,
                        quality=spec.quality,
                        settings=self.settings,
                        progress_hook=progress_hook,
                        use_download_range=download_range,
                        force_keyframes_at_cuts=force_keyframes_during_dl,
                        extract_audio_postprocessor=extract_during_dl,
                    )
                    info = self._extract_with_ytdlp(target_url, range_opts, download=True)
                    range_download_succeeded = _find_output_file(download_dir, source_prefix, source_ext) is not None
                except Exception as exc:
                    logger.warning(
                        "Job %s range download failed (%s); falling back to full download + trim",
                        job_id,
                        exc,
                    )
                    _remove_files(_collect_job_files(download_dir, source_prefix), download_dir)

            if not range_download_succeeded:
                full_opts = build_ytdlp_options(
                    output_template=output_tmpl,
                    ffmpeg_path=ffmpeg_path,
                    mode=mode,
                    quality=spec.quality,
                    settings=self.settings,
                    progress_hook=progress_hook,
                    extract_audio_postprocessor=extract_during_dl,
                )
                info = self._extract_with_ytdlp(target_url, full_opts, download=True)

            if info and "entries" in info and info["entries"]:
                info = info["entries"][0]

            source_file = _find_output_file(download_dir, source_prefix, source_ext)
            if not source_file or not source_file.is_file():
                raise RuntimeError("Download completed but output file was not found.")

            # 4. Smart Face-Tracking, Styled Captions (.ass), Trim & Encode
            cut_mode_used: str | None = None
            smart_crop_used: str | None = None
            captions_burned = False
            dynamic_crop_x: str | None = None
            temp_ass_path: Path | None = None

            try:
                if needs_ffmpeg_pass:
                    if (
                        spec.smart_crop
                        and spec.aspect_ratio != "original"
                        and spec.aspect_mode == "crop"
                        and mode in (VIDEO_MODES | {"gif"})
                    ):
                        self.job_store.update(
                            job_id,
                            status="tracking",
                            progress=62,
                            stage_message="Tracking speaker face...",
                        )
                        track_start = 0.0 if range_download_succeeded else start_time
                        track_end = None if range_download_succeeded else end_time
                        crop_res = compute_smart_crop_expression(
                            source_file,
                            start_time=track_start,
                            end_time=track_end,
                            playback_speed=spec.playback_speed,
                        )
                        dynamic_crop_x = crop_res.crop_x_expr
                        smart_crop_used = crop_res.engine

                    if spec.burn_captions and mode in VIDEO_MODES:
                        self.job_store.update(
                            job_id,
                            status="trimming",
                            progress=66,
                            stage_message="Styling captions...",
                        )
                        _title, _lang, sub_text, _auto = self._get_subtitle_content(
                            spec.validated_url,
                            lang=spec.caption_lang,
                            fmt="vtt",
                            auto=spec.caption_auto,
                        )
                        play_w, play_h = resolve_output_dimensions(
                            spec.aspect_ratio,
                            quality=spec.quality,
                            mode=mode,
                            gif_width=spec.gif_width,
                        )
                        candidate_ass = download_dir / f"{job_id}_caps.ass"
                        written = build_styled_ass_file(
                            sub_text,
                            candidate_ass,
                            style_name=spec.caption_style,
                            play_res_x=play_w,
                            play_res_y=play_h,
                            clip_start=start_time,
                            clip_end=end_time,
                            playback_speed=spec.playback_speed,
                        )
                        if written > 0 and candidate_ass.is_file():
                            temp_ass_path = candidate_ass
                            captions_burned = True
                        else:
                            raise ValidationError(
                                f"No caption lines matched this clip for '{spec.caption_lang}'."
                            )

                    self.job_store.update(
                        job_id,
                        status="trimming",
                        progress=70,
                        stage_message=(
                            "Generating palette-optimized GIF..."
                            if mode == "gif"
                            else (
                                "Burning captions & rendering clip..."
                                if captions_burned
                                else (
                                    "Trimming clip (frame-accurate)..."
                                    if spec.cut_mode == "accurate" or spec.has_filters
                                    else "Trimming clip (fast stream copy)..."
                                )
                            )
                        ),
                    )
                    trimmed_path = download_dir / f"{job_id}{extension}"
                    filter_args = dict(
                        gif_fps=spec.gif_fps,
                        gif_width=spec.gif_width,
                        quality=spec.quality,
                        aspect_ratio=spec.aspect_ratio,
                        aspect_mode=spec.aspect_mode,
                        fade_in_seconds=spec.fade_in_seconds,
                        fade_out_seconds=spec.fade_out_seconds,
                        normalize_audio=spec.normalize_audio,
                        playback_speed=spec.playback_speed,
                        source_duration=probe_duration,
                        dynamic_crop_x=dynamic_crop_x,
                        ass_subtitle_path=str(temp_ass_path) if temp_ass_path else None,
                        ffmpeg_threads=self.settings.ffmpeg_threads,
                    )
                    if range_download_succeeded:
                        cut_mode_used = trim_media(
                            ffmpeg_path=ffmpeg_path,
                            input_path=str(source_file),
                            output_path=str(trimmed_path),
                            mode=mode,
                            cut_mode="accurate" if (mode == "gif" or spec.has_filters) else ("fast" if spec.cut_mode == "fast" else "accurate"),
                            start_time=None,
                            end_time=None,
                            timeout=self.settings.ffmpeg_timeout_seconds,
                            **filter_args,
                        )
                    else:
                        cut_mode_used = trim_media(
                            ffmpeg_path=ffmpeg_path,
                            input_path=str(source_file),
                            output_path=str(trimmed_path),
                            mode=mode,
                            cut_mode=spec.cut_mode,
                            start_time=start_time,
                            end_time=end_time,
                            timeout=self.settings.ffmpeg_timeout_seconds,
                            **filter_args,
                        )
                    final_file = trimmed_path
                    _remove_files(_collect_job_files(download_dir, source_prefix), download_dir, keep=final_file)
                else:
                    final_file = source_file
            finally:
                if temp_ass_path is not None:
                    _remove_files([temp_ass_path], download_dir)

            # 5. Analyze & normalize video container if needed
            self.job_store.update(
                job_id,
                status="analyzing",
                progress=88,
                stage_message="Verifying media health...",
            )
            health = analyze_media(
                str(final_file),
                timeout=self.settings.ffprobe_timeout_seconds,
            )

            if mode == "video" and "mp4" not in str(health.get("container", "")).lower():
                self.job_store.update(
                    job_id,
                    status="fixing",
                    progress=94,
                    stage_message="Optimizing MP4 container...",
                )
                fixed_path = download_dir / f"{job_id}_fixed.mp4"
                try:
                    ensure_mp4_container(
                        ffmpeg_path=ffmpeg_path,
                        input_path=str(final_file),
                        output_path=str(fixed_path),
                        timeout=self.settings.ffmpeg_timeout_seconds,
                        ffmpeg_threads=self.settings.ffmpeg_threads,
                    )
                    _remove_files([final_file], download_dir, keep=fixed_path)
                    final_file = fixed_path
                    health = analyze_media(
                        str(final_file),
                        timeout=self.settings.ffprobe_timeout_seconds,
                    )
                except Exception as exc:
                    logger.warning("Job %s container fix failed: %s", job_id, exc)
                    _remove_files([fixed_path], download_dir)

            # Update final metadata
            update_fields: dict[str, Any] = {
                "filename": str(final_file.resolve()),
                "extension": extension,
                "mimetype": mimetype,
                "mode": mode,
                "cut_mode_used": cut_mode_used,
                "smart_crop_used": smart_crop_used,
                "captions_burned": captions_burned,
                "progress": 100,
                "status": "completed",
                "stage_message": "Ready to save",
            }
            if spec.validated_url.platform == "spotify":
                health.update({
                    "container": mode,
                    "source": "YouTube (Spotify Match)",
                    "original_query": search_query,
                })
                update_fields["health"] = health
            else:
                if info and info.get("title"):
                    update_fields["title"] = info.get("title")
                update_fields["health"] = health

            self.job_store.update(job_id, **update_fields)
            logger.info("Job %s completed successfully", job_id)

        except ValidationError as exc:
            logger.info("Job %s rejected by validation: %s", job_id, exc)
            _remove_files(_collect_job_files(download_dir, job_id), download_dir)
            self.job_store.update(
                job_id,
                status="error",
                error=str(exc),
                stage_message="Validation failed",
            )
        except Exception as exc:
            logger.error("Job %s failed: %s", job_id, exc)
            _remove_files(_collect_job_files(download_dir, job_id), download_dir)
            self.job_store.update(
                job_id,
                status="error",
                error=sanitize_provider_error(exc),
                stage_message="Failed",
            )
