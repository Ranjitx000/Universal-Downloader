"""External media provider helpers (Spotify metadata scraper and yt-dlp builders)."""

from __future__ import annotations

import logging
import shutil
from typing import Any, Callable
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from .browser import fetch_page_with_browser
from .config import Settings
from .proxy import ProxyPool, to_requests_proxies
from .validation import ValidationError, validate_media_url

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
)


def _read_bounded_text(response: requests.Response, max_bytes: int) -> str:
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_content(chunk_size=16_384):
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            break
        chunks.append(chunk)
    encoding = response.encoding or "utf-8"
    return b"".join(chunks).decode(encoding, errors="replace")


def fetch_spotify_metadata(
    url: str,
    *,
    settings: Settings,
    max_redirects: int = 3,
    session: requests.Session | None = None,
    proxy_pool: ProxyPool | None = None,
) -> dict[str, Any] | None:
    """Safely fetch public track metadata from an allowlisted Spotify URL.

    Redirects are handled manually so every hop is re-validated against the
    Spotify host allowlist and public-IP SSRF checks. Uses outbound proxy rotation
    when configured and falls back to headless Chromium if blocked.
    """
    current_url = url
    http = session or requests
    headers = {"User-Agent": settings.browser_user_agent, "Accept-Language": "en-US,en;q=0.9"}
    proxy_url = proxy_pool.acquire() if proxy_pool and proxy_pool.has_proxies else None
    last_validated_url = url

    for _ in range(max_redirects + 1):
        try:
            validated = validate_media_url(
                current_url,
                allowed_platforms=frozenset({"spotify"}),
                check_dns=not settings.allow_unsafe_local_dns,
            )
            last_validated_url = validated.url
        except ValidationError as exc:
            logger.warning("Blocked Spotify URL hop: %s", exc)
            return None

        req_kwargs: dict[str, Any] = {
            "headers": headers,
            "timeout": (5, 10),
            "allow_redirects": False,
            "stream": True,
        }
        proxies = to_requests_proxies(proxy_url)
        if proxies is not None:
            req_kwargs["proxies"] = proxies

        try:
            response = http.get(validated.url, **req_kwargs)
        except requests.RequestException as exc:
            logger.error("Spotify fetch error: %s", exc)
            if proxy_pool and proxy_url:
                proxy_pool.mark_failed(proxy_url)
                proxy_url = proxy_pool.acquire(exclude={proxy_url})
            break

        try:
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location")
                if not location:
                    return None
                current_url = urljoin(validated.url, location)
                continue

            if response.status_code != 200:
                if proxy_pool and proxy_url and response.status_code in {403, 429, 502, 503}:
                    proxy_pool.mark_failed(proxy_url)
                    proxy_url = proxy_pool.acquire(exclude={proxy_url})
                break

            html = _read_bounded_text(response, settings.spotify_max_bytes)
        finally:
            response.close()

        if proxy_pool and proxy_url:
            proxy_pool.mark_success(proxy_url)
        parsed = parse_spotify_html(html)
        if parsed is not None:
            return parsed
        break

    # Headless browser fallback for bot-challenged or JS-rendered Spotify pages
    if settings.headless_browser_enabled:
        page = fetch_page_with_browser(
            last_validated_url,
            settings=settings,
            proxy_url=proxy_url,
        )
        if page is not None and page.html:
            return parse_spotify_html(page.html)

    return None


def parse_spotify_html(html: str) -> dict[str, Any] | None:
    """Parse Spotify track/artist/artwork from OpenGraph tags and page title."""
    soup = BeautifulSoup(html, "html.parser")

    og_title_tag = soup.find("meta", property="og:title")
    og_desc_tag = soup.find("meta", property="og:description")
    og_image_tag = soup.find("meta", property="og:image")

    og_title = og_title_tag.get("content", "").strip() if og_title_tag else ""
    og_desc = og_desc_tag.get("content", "").strip() if og_desc_tag else ""
    og_image = og_image_tag.get("content", "").strip() if og_image_tag else ""

    page_title = soup.title.string.strip() if soup.title and soup.title.string else ""
    clean_title = page_title.replace(" | Spotify", "").strip()

    track = og_title or clean_title
    artist = ""

    for marker in (" - song and lyrics by ", " - song by "):
        if marker in clean_title:
            left, right = clean_title.split(marker, 1)
            track = left.strip()
            artist = right.strip()
            break

    if not artist and " · " in og_desc:
        parts = [p.strip() for p in og_desc.split(" · ") if p.strip()]
        if parts:
            artist = parts[0]

    if not artist and " - " in track:
        left, right = track.split(" - ", 1)
        artist = left.strip()
        track = right.strip()

    if not track:
        return None

    return {
        "track": track,
        "artist": artist,
        "thumbnail": og_image if og_image.startswith(("https://", "http://")) else "",
    }


def build_video_format_selector(quality: str, mode: str = "video") -> str:
    """Build a yt-dlp format selector for requested height cap and container."""
    is_best = quality == "best"
    height_filter = "" if is_best else f"[height<={int(quality)}]"

    if mode == "webm":
        return (
            f"bv*{height_filter}[ext=webm]+ba[ext=webm]/"
            f"bv*{height_filter}+ba/b{height_filter}[ext=webm]/b{height_filter}/best"
        )
    if mode == "mkv":
        return f"bv*{height_filter}+ba/b{height_filter}/best"

    # MP4 (default): prefer H.264/MP4 + M4A for broadest playback compatibility
    return (
        f"bv*{height_filter}[vcodec^=avc1][ext=mp4]+ba[ext=m4a]/"
        f"bv*{height_filter}[ext=mp4]+ba[ext=m4a]/"
        f"bv*{height_filter}+ba/b{height_filter}[ext=mp4]/b{height_filter}/best"
    )


def build_ytdlp_options(
    *,
    output_template: str,
    ffmpeg_path: str,
    mode: str,
    quality: str,
    settings: Settings,
    progress_hook: Callable[[dict[str, Any]], None] | None = None,
    use_download_range: tuple[float, float] | None = None,
    force_keyframes_at_cuts: bool = False,
    extract_audio_postprocessor: bool = True,
    proxy_url: str | None = None,
    cookiefile: str | None = None,
) -> dict[str, Any]:
    """Construct hardened yt-dlp options dictionary."""
    opts: dict[str, Any] = {
        "outtmpl": output_template,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "ffmpeg_location": ffmpeg_path,
        "concurrent_fragment_downloads": 4,
        "restrictfilenames": True,
        "user_agent": settings.browser_user_agent,
        "retries": 3,
        "fragment_retries": 3,
        "socket_timeout": settings.yt_dlp_socket_timeout,
        "max_filesize": settings.max_file_size_bytes,
    }

    if proxy_url:
        opts["proxy"] = proxy_url
    if cookiefile:
        opts["cookiefile"] = cookiefile
    js_runtime = detect_js_runtime(settings.ytdlp_js_runtime)
    if js_runtime:
        opts.setdefault("js_runtimes", {js_runtime: {}})
        opts.setdefault("remote_components", ["ejs:github"])

    if progress_hook is not None:
        opts["progress_hooks"] = [progress_hook]

    if use_download_range is not None:
        from yt_dlp.utils import download_range_func

        start_s, end_s = use_download_range
        opts["download_ranges"] = download_range_func(None, [(start_s, end_s)])
        opts["force_keyframes_at_cuts"] = force_keyframes_at_cuts

    if mode in {"mp3", "m4a", "wav", "flac"}:
        opts["format"] = "bestaudio[ext=m4a]/bestaudio/best" if mode == "m4a" else "bestaudio/best"
        if extract_audio_postprocessor:
            pp: dict[str, Any] = {
                "key": "FFmpegExtractAudio",
                "preferredcodec": mode,
            }
            if mode in {"mp3", "m4a"}:
                pp["preferredquality"] = "192"
            opts["postprocessors"] = [pp]
    elif mode == "gif":
        # Fetch a compact MP4 source; FFmpeg converts to palette-optimized GIF afterwards.
        opts["format"] = build_video_format_selector("720", mode="video")
        opts["merge_output_format"] = "mp4"
    else:
        container_ext = "mp4" if mode == "video" else mode
        opts["format"] = build_video_format_selector(quality, mode=mode)
        opts["merge_output_format"] = container_ext

    return opts


def detect_js_runtime(preferred: str = "") -> str | None:
    """Return an available JS runtime name for yt-dlp challenge solving."""
    candidates = [preferred] if preferred else ["deno", "node"]
    for name in candidates:
        cleaned = (name or "").strip().lower()
        if cleaned and shutil.which(cleaned):
            return cleaned
    return None


def is_curl_cffi_available() -> bool:
    """Return True if curl_cffi is installed for TLS fingerprint impersonation."""
    try:
        import curl_cffi  # noqa: F401
        return True
    except ImportError:
        return False


def resolve_impersonate_target(target_name: str) -> Any | None:
    """Return a validated yt-dlp ImpersonateTarget if supported, else None."""
    cleaned = (target_name or "").strip().lower()
    if not cleaned or not is_curl_cffi_available():
        return None
    try:
        import yt_dlp
        from yt_dlp.networking.impersonate import ImpersonateTarget

        target = ImpersonateTarget.from_str(cleaned)
        probe = yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True})
        if probe._impersonate_target_available(target):
            return target
    except Exception as exc:
        logger.debug("Impersonate target '%s' unavailable: %s", cleaned, exc)
    return None


def build_youtube_extractor_args(
    settings: Settings,
    *,
    player_clients: str | None = None,
) -> dict[str, Any]:
    """Build yt-dlp extractor_args for YouTube multi-client and PO token providers."""
    extractor_args: dict[str, Any] = {}
    if player_clients and player_clients != "default":
        clients = [c.strip() for c in player_clients.split(",") if c.strip()]
        if clients:
            extractor_args["youtube"] = {"player_client": clients}
    if settings.ytdlp_pot_base_url:
        extractor_args["youtubepot-bgutilhttp"] = {
            "base_url": [settings.ytdlp_pot_base_url],
        }
    return extractor_args


def is_youtube_url(url: str) -> bool:
    """Return True if the URL appears to target YouTube."""
    lowered = (url or "").lower()
    return any(host in lowered for host in ("youtube.com", "youtu.be", "youtube-nocookie.com"))


def sanitize_provider_error(exc: Exception) -> str:
    """Map raw yt-dlp/network exceptions to safe user-facing messages."""
    raw = str(exc)
    lowered = raw.lower()
    if (
        "not a bot" in lowered
        or "confirm you" in lowered
        or "captcha" in lowered
        or "too many requests" in lowered
        or "429" in lowered
    ):
        return "The platform temporarily blocked this request with an anti-bot check. Please try again shortly."
    if "private" in lowered or "sign in" in lowered or "login" in lowered:
        return "This media is private or requires login and cannot be downloaded."
    if "age" in lowered and ("restricted" in lowered or "confirm" in lowered):
        return "This video is age-restricted and cannot be downloaded anonymously."
    if "unavailable" in lowered or "removed" in lowered or "not available" in lowered:
        return "This media is unavailable or has been removed."
    if "copyright" in lowered:
        return "This media cannot be downloaded due to platform restrictions."
    if "larger than max-filesize" in lowered or "file is larger" in lowered:
        return "Requested file exceeds the maximum allowed server size limit."
    if "timed out" in lowered or "timeout" in lowered:
        return "The request timed out while contacting the media platform."
    if "live" in lowered and "event" in lowered:
        return "Live streams cannot be trimmed or downloaded right now."
    if "ffmpeg" in lowered and ("not found" in lowered or "not installed" in lowered):
        return "FFmpeg is not installed on the server. Run `python install_ffmpeg.py` and retry."
    if "geo" in lowered or "country" in lowered:
        return "This video is geo-restricted and cannot be accessed by this server."
    return "Failed to process this media link. Please verify the URL and try again."
