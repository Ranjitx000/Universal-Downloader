"""Strict URL validation, SSRF protection, and input/output sanitizers."""

from __future__ import annotations

import ipaddress
import re
import socket
import uuid
from dataclasses import dataclass
from typing import Callable
from urllib.parse import parse_qs, urlsplit

MAX_URL_LENGTH = 2048

ALLOWED_HOSTS: dict[str, frozenset[str]] = {
    "youtube": frozenset({
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
        "www.youtu.be",
        "youtube-nocookie.com",
        "www.youtube-nocookie.com",
    }),
    "instagram": frozenset({
        "instagram.com",
        "www.instagram.com",
    }),
    "facebook": frozenset({
        "facebook.com",
        "www.facebook.com",
        "m.facebook.com",
        "web.facebook.com",
        "fb.watch",
        "www.fb.watch",
    }),
    "spotify": frozenset({
        "open.spotify.com",
        "spotify.com",
        "www.spotify.com",
        "spotify.link",
    }),
}

HOST_TO_PLATFORM: dict[str, str] = {
    host: platform
    for platform, hosts in ALLOWED_HOSTS.items()
    for host in hosts
}

SUPPORTED_MODES: dict[str, tuple[str, str]] = {
    "video": (".mp4", "video/mp4"),
    "mp4": (".mp4", "video/mp4"),
    "mkv": (".mkv", "video/x-matroska"),
    "webm": (".webm", "video/webm"),
    "gif": (".gif", "image/gif"),
    "audio": (".mp3", "audio/mpeg"),
    "mp3": (".mp3", "audio/mpeg"),
    "m4a": (".m4a", "audio/mp4"),
    "wav": (".wav", "audio/wav"),
    "flac": (".flac", "audio/flac"),
}

VIDEO_MODES: frozenset[str] = frozenset({"video", "mkv", "webm"})
AUDIO_MODES: frozenset[str] = frozenset({"mp3", "m4a", "wav", "flac"})

SUPPORTED_GIF_FPS: frozenset[int] = frozenset({8, 10, 12, 15, 20, 24})
SUPPORTED_GIF_WIDTHS: frozenset[int] = frozenset({320, 480, 640, 720})
SUPPORTED_ASPECT_RATIOS: frozenset[str] = frozenset({"original", "9:16", "1:1", "4:5"})
SUPPORTED_ASPECT_MODES: frozenset[str] = frozenset({"crop", "pad"})
SUPPORTED_PLAYBACK_SPEEDS: frozenset[float] = frozenset({0.5, 0.75, 1.0, 1.25, 1.5, 2.0})
SUPPORTED_CAPTION_STYLES: frozenset[str] = frozenset({"bold", "highlight", "minimal"})
CAPTION_LANG_RE = re.compile(r"^[A-Za-z0-9_-]{1,24}$")
MAX_AUDIO_FADE_SECONDS = 10.0

QUALITY_ALIASES: dict[str, str] = {
    "4k": "2160",
    "uhd": "2160",
    "2k": "1440",
    "qhd": "1440",
}

SUPPORTED_QUALITIES: frozenset[str] = frozenset({
    "best",
    "2160",
    "1440",
    "1080",
    "720",
    "480",
    "360",
})
SUPPORTED_CUT_MODES: frozenset[str] = frozenset({"accurate", "fast"})

YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
TIMESTAMP_RE = re.compile(
    r"^(?:(?P<hours>\d{1,3}):)?(?P<minutes>\d{1,2}):(?P<seconds>\d{1,2})(?:\.(?P<frac>\d{1,3}))?$"
)
CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
FILENAME_BAD_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]+')
MULTISPACE_RE = re.compile(r"\s+")


class ValidationError(ValueError):
    """Raised when user input fails security or domain validation."""


@dataclass(frozen=True)
class ValidatedUrl:
    url: str
    platform: str
    hostname: str
    youtube_id: str | None = None


@dataclass(frozen=True)
class DownloadSpec:
    validated_url: ValidatedUrl
    mode: str  # normalized: 'video', 'mkv', 'webm', 'gif', 'mp3', 'm4a', 'wav', 'flac'
    extension: str
    mimetype: str
    quality: str
    cut_mode: str  # 'accurate' or 'fast'
    start_time: float | None
    end_time: float | None
    gif_fps: int = 12
    gif_width: int = 480
    aspect_ratio: str = "original"
    aspect_mode: str = "crop"
    fade_in_seconds: float = 0.0
    fade_out_seconds: float = 0.0
    normalize_audio: bool = False
    playback_speed: float = 1.0
    smart_crop: bool = False
    burn_captions: bool = False
    caption_lang: str = "en"
    caption_auto: bool | None = None
    caption_style: str = "bold"

    @property
    def is_trimmed(self) -> bool:
        return self.start_time is not None or self.end_time is not None

    @property
    def has_filters(self) -> bool:
        return (
            self.aspect_ratio != "original"
            or self.fade_in_seconds > 0
            or self.fade_out_seconds > 0
            or self.normalize_audio
            or abs(self.playback_speed - 1.0) > 1e-6
            or self.smart_crop
            or self.burn_captions
        )


ResolverFn = Callable[[str], list[str]]


def default_dns_resolver(hostname: str) -> list[str]:
    """Resolve hostname to IP address strings."""
    infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr:
            ips.append(sockaddr[0])
    return ips


def is_public_ip(raw_ip: str) -> bool:
    """Return True only if the IP address is globally routable."""
    # Strip IPv6 zone identifier if present (e.g. fe80::1%eth0)
    cleaned = raw_ip.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global


def extract_youtube_id(url: str) -> str | None:
    """Extract an 11-character YouTube video ID from standard URL shapes."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    path_parts = [p for p in parts.path.split("/") if p]

    candidate: str | None = None
    if host in {"youtu.be", "www.youtu.be"} and path_parts:
        candidate = path_parts[0]
    elif host in ALLOWED_HOSTS["youtube"]:
        if parts.path == "/watch":
            qs = parse_qs(parts.query)
            candidate = qs.get("v", [None])[0]
        elif len(path_parts) >= 2 and path_parts[0] in {"shorts", "embed", "live", "v"}:
            candidate = path_parts[1]

    if candidate and YOUTUBE_ID_RE.match(candidate):
        return candidate
    return None


def validate_media_url(
    raw_url: str,
    *,
    allowed_platforms: frozenset[str] | None = None,
    check_dns: bool = True,
    resolver: ResolverFn | None = None,
) -> ValidatedUrl:
    """Validate URL scheme, length, allowlisted host, and SSRF IP safety."""
    if not isinstance(raw_url, str):
        raise ValidationError("URL must be a string.")
    url = raw_url.strip()
    if not url:
        raise ValidationError("Please enter a valid URL.")
    if len(url) > MAX_URL_LENGTH:
        raise ValidationError("URL exceeds maximum allowed length.")
    if CONTROL_CHARS_RE.search(url) or any(ch.isspace() for ch in url):
        raise ValidationError("URL contains invalid characters.")

    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValidationError("Only http and https URLs are allowed.")
    if parts.username is not None or parts.password is not None:
        raise ValidationError("URLs containing credentials are not allowed.")
    if not parts.hostname:
        raise ValidationError("URL is missing a valid hostname.")

    hostname = parts.hostname.lower().rstrip(".")

    # Reject raw IP literals unconditionally (not in allowlist anyway)
    try:
        ipaddress.ip_address(hostname)
        raise ValidationError("Direct IP URLs are not allowed.")
    except ValueError:
        pass

    platform = HOST_TO_PLATFORM.get(hostname)
    if platform is None:
        raise ValidationError(
            "Unsupported platform. Paste a YouTube, Instagram, Facebook, or Spotify URL."
        )
    if allowed_platforms is not None and platform not in allowed_platforms:
        raise ValidationError(f"URL host is not allowed for this action ({platform}).")

    if check_dns:
        resolve = resolver or default_dns_resolver
        try:
            ips = resolve(hostname)
        except OSError as exc:
            raise ValidationError(f"Could not resolve hostname '{hostname}'.") from exc
        if not ips:
            raise ValidationError(f"Hostname '{hostname}' did not resolve to any address.")
        for ip_str in ips:
            if not is_public_ip(ip_str):
                raise ValidationError("URL resolves to a restricted network address.")

    yt_id = extract_youtube_id(url) if platform == "youtube" else None
    return ValidatedUrl(url=url, platform=platform, hostname=hostname, youtube_id=yt_id)


def parse_timestamp(value) -> float | None:
    """Parse seconds (int/float/numeric string) or HH:MM:SS(.mmm) / MM:SS(.mmm)."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValidationError("Timestamp cannot be a boolean.")
    if isinstance(value, (int, float)):
        num = float(value)
        if num != num or num < 0 or num > 86400 * 7:
            raise ValidationError("Timestamp is out of valid range.")
        return round(num, 3)
    if not isinstance(value, str):
        raise ValidationError("Invalid timestamp format.")

    text = value.strip()
    if not text:
        return None

    # Plain numeric seconds string (e.g. "95" or "95.5")
    try:
        num = float(text)
        if num != num or num < 0 or num > 86400 * 7:
            raise ValidationError("Timestamp is out of valid range.")
        return round(num, 3)
    except ValueError:
        pass

    match = TIMESTAMP_RE.match(text)
    if not match:
        raise ValidationError(f"Invalid timestamp '{text}'. Use HH:MM:SS or MM:SS.")

    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes"))
    seconds = int(match.group("seconds"))
    frac_str = match.group("frac")
    frac = float(f"0.{frac_str}") if frac_str else 0.0

    if minutes >= 60 or seconds >= 60:
        raise ValidationError(f"Invalid timestamp '{text}'. Minutes and seconds must be under 60.")

    total = hours * 3600 + minutes * 60 + seconds + frac
    return round(total, 3)


def format_timestamp(seconds: float) -> str:
    """Format seconds as HH:MM:SS (or HH:MM:SS.mmm when fractional)."""
    total_ms = int(round(max(0.0, seconds) * 1000))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    if ms:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def validate_trim_range(
    start_time: float | None,
    end_time: float | None,
    *,
    max_clip_duration: int,
    total_duration: float | None = None,
) -> tuple[float | None, float | None]:
    """Validate start/end bounds against clip limit and optional media duration."""
    if start_time is None and end_time is None:
        return None, None

    effective_start = 0.0 if start_time is None else start_time
    if effective_start < 0:
        raise ValidationError("Start time cannot be negative.")

    if total_duration is not None and total_duration > 0:
        if effective_start >= total_duration:
            raise ValidationError(
                f"Start time ({format_timestamp(effective_start)}) must be before "
                f"video duration ({format_timestamp(total_duration)})."
            )
        if end_time is not None:
            # Allow slight float rounding from YouTube metadata (+1.0s)
            if end_time > total_duration + 1.0:
                raise ValidationError(
                    f"End time ({format_timestamp(end_time)}) exceeds video duration "
                    f"({format_timestamp(total_duration)})."
                )
            end_time = min(end_time, float(total_duration))

    if end_time is not None:
        if end_time <= effective_start:
            raise ValidationError("End time must be greater than start time.")
        clip_len = end_time - effective_start
        if clip_len > max_clip_duration:
            raise ValidationError(
                f"Clip length ({format_timestamp(clip_len)}) exceeds maximum allowed "
                f"duration ({format_timestamp(max_clip_duration)})."
            )
    elif total_duration is not None and total_duration > 0:
        clip_len = total_duration - effective_start
        if clip_len > max_clip_duration:
            raise ValidationError(
                f"Clip length ({format_timestamp(clip_len)}) exceeds maximum allowed "
                f"duration ({format_timestamp(max_clip_duration)}). Please set an end time."
            )

    return start_time, end_time


def validate_download_request(
    payload: dict,
    *,
    max_clip_duration: int,
    max_gif_duration: int = 30,
    check_dns: bool = True,
    resolver: ResolverFn | None = None,
) -> DownloadSpec:
    """Validate and normalize a POST /api/download_job payload."""
    if not isinstance(payload, dict):
        raise ValidationError("Request body must be a JSON object.")

    validated_url = validate_media_url(
        payload.get("url", ""),
        check_dns=check_dns,
        resolver=resolver,
    )

    raw_mode = str(payload.get("mode", "video")).strip().lower()
    if raw_mode not in SUPPORTED_MODES:
        raise ValidationError(
            "Invalid mode. Choose 'video' ('mp4'), 'mkv', 'webm', 'gif', 'mp3' ('audio'), 'm4a', 'wav', or 'flac'."
        )
    if raw_mode == "audio":
        normalized_mode = "mp3"
    elif raw_mode == "mp4":
        normalized_mode = "video"
    else:
        normalized_mode = raw_mode

    if validated_url.platform == "spotify" and normalized_mode == "gif":
        raise ValidationError("GIF export is not supported for Spotify links.")

    # Spotify always resolves to audio
    if validated_url.platform == "spotify" and normalized_mode in VIDEO_MODES:
        normalized_mode = "mp3"

    ext, mimetype = SUPPORTED_MODES[normalized_mode]

    raw_quality = str(payload.get("quality", "720")).strip().lower().removesuffix("p")
    raw_quality = QUALITY_ALIASES.get(raw_quality, raw_quality)
    if raw_quality not in SUPPORTED_QUALITIES:
        raise ValidationError(
            "Invalid quality. Choose 'best', '2160' ('4k'), '1440' ('2k'), '1080', '720', '480', or '360'."
        )

    raw_cut_mode = str(payload.get("cut_mode", "accurate")).strip().lower()
    if raw_cut_mode not in SUPPORTED_CUT_MODES:
        raise ValidationError("Invalid cut_mode. Choose 'accurate' or 'fast'.")

    gif_fps = 12
    gif_width = 480
    if normalized_mode == "gif":
        raw_fps = payload.get("gif_fps", 12)
        raw_width = payload.get("gif_width", 480)
        try:
            gif_fps = int(raw_fps)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Invalid gif_fps. Choose 8, 10, 12, 15, 20, or 24.") from exc
        if gif_fps not in SUPPORTED_GIF_FPS:
            raise ValidationError("Invalid gif_fps. Choose 8, 10, 12, 15, 20, or 24.")
        try:
            gif_width = int(raw_width)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Invalid gif_width. Choose 320, 480, 640, or 720.") from exc
        if gif_width not in SUPPORTED_GIF_WIDTHS:
            raise ValidationError("Invalid gif_width. Choose 320, 480, 640, or 720.")

    aspect_ratio = str(payload.get("aspect_ratio", "original")).strip().lower()
    if aspect_ratio not in SUPPORTED_ASPECT_RATIOS:
        raise ValidationError("Invalid aspect_ratio. Choose 'original', '9:16', '1:1', or '4:5'.")

    aspect_mode = str(payload.get("aspect_mode", "crop")).strip().lower()
    if aspect_mode not in SUPPORTED_ASPECT_MODES:
        raise ValidationError("Invalid aspect_mode. Choose 'crop' or 'pad'.")

    try:
        fade_in_seconds = float(payload.get("fade_in_seconds", 0) or 0)
        fade_out_seconds = float(payload.get("fade_out_seconds", 0) or 0)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Fade durations must be valid numbers.") from exc
    if (
        fade_in_seconds != fade_in_seconds
        or fade_out_seconds != fade_out_seconds
        or not (0.0 <= fade_in_seconds <= MAX_AUDIO_FADE_SECONDS)
        or not (0.0 <= fade_out_seconds <= MAX_AUDIO_FADE_SECONDS)
    ):
        raise ValidationError(f"Fade durations must be between 0 and {MAX_AUDIO_FADE_SECONDS:g} seconds.")

    normalize_audio = bool(payload.get("normalize_audio", False))

    try:
        playback_speed = float(payload.get("playback_speed", 1.0) or 1.0)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Invalid playback_speed.") from exc
    if playback_speed not in SUPPORTED_PLAYBACK_SPEEDS:
        raise ValidationError("Invalid playback_speed. Choose 0.5, 0.75, 1, 1.25, 1.5, or 2.")

    smart_crop = bool(payload.get("smart_crop", False))
    burn_captions = bool(payload.get("burn_captions", False))
    caption_lang = str(payload.get("caption_lang", "en") or "en").strip()
    if burn_captions and not CAPTION_LANG_RE.match(caption_lang):
        raise ValidationError("Invalid caption_lang.")
    raw_cap_auto = payload.get("caption_auto")
    caption_auto = raw_cap_auto if isinstance(raw_cap_auto, bool) else None
    caption_style = str(payload.get("caption_style", "bold") or "bold").strip().lower()
    if caption_style not in SUPPORTED_CAPTION_STYLES:
        raise ValidationError("Invalid caption_style. Choose 'bold', 'highlight', or 'minimal'.")

    # Audio-only modes ignore aspect framing/tracking/captions; GIF ignores audio polish & captions.
    if normalized_mode in AUDIO_MODES:
        aspect_ratio = "original"
        smart_crop = False
        burn_captions = False
    if normalized_mode == "gif":
        fade_in_seconds = 0.0
        fade_out_seconds = 0.0
        normalize_audio = False
        burn_captions = False
    if aspect_ratio == "original" or aspect_mode != "crop":
        smart_crop = False
    if validated_url.platform == "spotify":
        burn_captions = False
        smart_crop = False

    start_time = parse_timestamp(payload.get("start_time"))
    end_time = parse_timestamp(payload.get("end_time"))

    if validated_url.platform == "spotify" and (start_time is not None or end_time is not None):
        raise ValidationError("Timestamp trimming is not supported for Spotify links.")

    if validated_url.platform == "youtube" and not validated_url.youtube_id:
        raise ValidationError("Please provide a valid single YouTube video URL.")

    effective_max = max_gif_duration if normalized_mode == "gif" else max_clip_duration
    start_time, end_time = validate_trim_range(
        start_time,
        end_time,
        max_clip_duration=effective_max,
    )

    return DownloadSpec(
        validated_url=validated_url,
        mode=normalized_mode,
        extension=ext,
        mimetype=mimetype,
        quality=raw_quality,
        cut_mode=raw_cut_mode,
        start_time=start_time,
        end_time=end_time,
        gif_fps=gif_fps,
        gif_width=gif_width,
        aspect_ratio=aspect_ratio,
        aspect_mode=aspect_mode,
        fade_in_seconds=round(fade_in_seconds, 2),
        fade_out_seconds=round(fade_out_seconds, 2),
        normalize_audio=normalize_audio,
        playback_speed=playback_speed,
        smart_crop=smart_crop,
        burn_captions=burn_captions,
        caption_lang=caption_lang,
        caption_auto=caption_auto,
        caption_style=caption_style,
    )


def validate_job_id(job_id: str) -> str:
    """Validate that a job_id is a canonical UUID string."""
    try:
        parsed = uuid.UUID(str(job_id))
    except (ValueError, TypeError) as exc:
        raise ValidationError("Invalid job ID format.") from exc
    return str(parsed)


def sanitize_filename(title: str | None, *, fallback: str = "media", max_length: int = 80) -> str:
    """Produce a safe, portable download filename stem (no extension)."""
    if not title:
        return fallback
    cleaned = FILENAME_BAD_RE.sub(" ", str(title))
    cleaned = MULTISPACE_RE.sub(" ", cleaned).strip(" ._-")
    # Strip trailing/leading dots and restrict overly exotic control bytes
    cleaned = "".join(ch for ch in cleaned if ch.isprintable() and ch not in {"\r", "\n"})
    cleaned = cleaned[:max_length].strip(" .")
    if not cleaned:
        return fallback
    # Avoid Windows reserved device names
    if cleaned.upper() in {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        return fallback
    return cleaned
