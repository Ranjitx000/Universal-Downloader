"""YouTube/public caption track discovery, safe download, and VTT/SRT cue parser."""

from __future__ import annotations

import html
import logging
import re
import tempfile
from pathlib import Path
from typing import Any

import yt_dlp

from .config import Settings
from .proxy import ProxyPool, run_with_proxy_failover
from .validation import ValidationError

logger = logging.getLogger(__name__)

LANG_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,24}$")
VTT_CUE_TIME_RE = re.compile(
    r"(?P<sh>\d{1,2}):(?P<sm>\d{2}):(?P<ss>\d{2})[.,](?P<sms>\d{3})\s*-->\s*"
    r"(?P<eh>\d{1,2}):(?P<em>\d{2}):(?P<es>\d{2})[.,](?P<ems>\d{3})"
)
VTT_SHORT_TIME_RE = re.compile(
    r"(?P<sm>\d{2}):(?P<ss>\d{2})[.,](?P<sms>\d{3})\s*-->\s*"
    r"(?P<em>\d{2}):(?P<es>\d{2})[.,](?P<ems>\d{3})"
)
INLINE_TAG_RE = re.compile(r"<[^>]+>")
MAX_SUBTITLE_BYTES = 5 * 1024 * 1024
MAX_TRANSCRIPT_CUES = 3000
MAX_TRACKS = 40


def validate_subtitle_lang(lang: str) -> str:
    cleaned = str(lang or "").strip()
    if not LANG_CODE_RE.match(cleaned):
        raise ValidationError("Invalid subtitle language code.")
    return cleaned


def validate_subtitle_format(fmt: str) -> str:
    cleaned = str(fmt or "srt").strip().lower()
    if cleaned not in {"srt", "vtt"}:
        raise ValidationError("Invalid subtitle format. Choose 'srt' or 'vtt'.")
    return cleaned


def extract_subtitle_tracks(info: dict[str, Any]) -> list[dict[str, Any]]:
    """Build a compact deduplicated list of manual and auto-generated subtitle tracks."""
    tracks: list[dict[str, Any]] = []
    seen: set[tuple[str, bool]] = set()

    def _add_group(group: Any, is_auto: bool) -> None:
        if not isinstance(group, dict):
            return
        for lang, entries in group.items():
            if not isinstance(lang, str) or not LANG_CODE_RE.match(lang):
                continue
            if lang == "live_chat":
                continue
            key = (lang, is_auto)
            if key in seen:
                continue
            seen.add(key)
            name = lang
            if isinstance(entries, list) and entries:
                first = entries[0]
                if isinstance(first, dict) and first.get("name"):
                    name = str(first["name"])[:60]
            tracks.append({"lang": lang, "name": name, "auto": is_auto})

    _add_group(info.get("subtitles"), is_auto=False)
    _add_group(info.get("automatic_captions"), is_auto=True)

    # Prioritize manual tracks and English variants first for fast selection.
    def _sort_key(item: dict[str, Any]) -> tuple[int, int, str]:
        lang_l = item["lang"].lower()
        is_en = 0 if lang_l in {"en", "en-us", "en-gb", "en-orig"} or lang_l.startswith("en-") else 1
        return (1 if item["auto"] else 0, is_en, item["name"].lower())

    tracks.sort(key=_sort_key)
    return tracks[:MAX_TRACKS]


def _to_seconds(h: str | None, m: str, s: str, ms: str) -> float:
    hours = int(h or 0)
    return round(hours * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0, 3)


def parse_subtitle_cues(raw_text: str) -> list[dict[str, Any]]:
    """Parse WebVTT or SRT subtitle text into clean deduplicated cue dicts."""
    if not raw_text:
        return []

    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n{2,}", normalized)
    cues: list[dict[str, Any]] = []
    last_text = ""

    for block in blocks:
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        if lines[0].startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue

        time_idx = -1
        start_s = 0.0
        end_s = 0.0
        for idx, line in enumerate(lines):
            match_long = VTT_CUE_TIME_RE.search(line)
            if match_long:
                time_idx = idx
                start_s = _to_seconds(
                    match_long.group("sh"),
                    match_long.group("sm"),
                    match_long.group("ss"),
                    match_long.group("sms"),
                )
                end_s = _to_seconds(
                    match_long.group("eh"),
                    match_long.group("em"),
                    match_long.group("es"),
                    match_long.group("ems"),
                )
                break
            match_short = VTT_SHORT_TIME_RE.search(line)
            if match_short:
                time_idx = idx
                start_s = _to_seconds(
                    None,
                    match_short.group("sm"),
                    match_short.group("ss"),
                    match_short.group("sms"),
                )
                end_s = _to_seconds(
                    None,
                    match_short.group("em"),
                    match_short.group("es"),
                    match_short.group("ems"),
                )
                break

        if time_idx < 0 or end_s <= start_s:
            continue

        body_lines = lines[time_idx + 1 :]
        if not body_lines:
            continue
        cleaned_text = html.unescape(INLINE_TAG_RE.sub("", " ".join(body_lines)))
        cleaned_text = " ".join(cleaned_text.split()).strip()
        if not cleaned_text or cleaned_text == last_text:
            continue

        # Collapse YouTube rolling duplicate prefixes when cue length is tiny.
        if cues and (start_s - cues[-1]["start"]) < 0.15 and cleaned_text.startswith(cues[-1]["text"]):
            cues[-1]["text"] = cleaned_text
            cues[-1]["end"] = max(cues[-1]["end"], end_s)
            last_text = cleaned_text
            continue

        cues.append({"start": start_s, "end": end_s, "text": cleaned_text})
        last_text = cleaned_text
        if len(cues) >= MAX_TRANSCRIPT_CUES:
            break

    return cues


def download_subtitle_content(
    url: str,
    *,
    lang: str,
    fmt: str,
    settings: Settings,
    auto: bool | None = None,
    proxy_pool: ProxyPool | None = None,
) -> tuple[str, str, str, bool]:
    """Fetch subtitle text via yt-dlp into an isolated temp directory.

    Returns (title, actual_lang, content_text, is_auto).
    """
    safe_lang = validate_subtitle_lang(lang)
    safe_fmt = validate_subtitle_format(fmt)

    with tempfile.TemporaryDirectory(prefix="rp_subs_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        want_manual = True if auto is None else not auto
        want_auto = True if auto is None else bool(auto)

        def _fetch(proxy_url: str | None):
            ydl_opts: dict[str, Any] = {
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "skip_download": True,
                "writesubtitles": want_manual,
                "writeautomaticsub": want_auto,
                "subtitleslangs": [safe_lang],
                "subtitlesformat": f"{safe_fmt}/vtt/srt/best",
                "outtmpl": str(tmp_path / "caption.%(ext)s"),
                "socket_timeout": settings.yt_dlp_socket_timeout,
                "user_agent": settings.browser_user_agent,
            }
            if proxy_url:
                ydl_opts["proxy"] = proxy_url

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                extracted = ydl.extract_info(url, download=True)
                if extracted and "entries" in extracted and extracted["entries"]:
                    extracted = extracted["entries"][0]
                return extracted

        info = run_with_proxy_failover(
            proxy_pool,
            _fetch,
            max_retries=settings.proxy_max_retries,
        )

        candidates = sorted(
            p for p in tmp_path.iterdir()
            if p.is_file() and p.suffix.lower() in {f".{safe_fmt}", ".vtt", ".srt"}
        )
        if not candidates:
            raise ValidationError(f"No captions found for language '{safe_lang}'.")

        chosen = next((p for p in candidates if p.suffix.lower() == f".{safe_fmt}"), candidates[0])
        size = chosen.stat().st_size
        if size > MAX_SUBTITLE_BYTES:
            raise ValidationError("Subtitle file exceeds maximum allowed size.")

        text = chosen.read_text(encoding="utf-8", errors="replace")
        title = (info or {}).get("title") or "subtitles"
        used_auto = bool(
            auto is True
            or (
                auto is None
                and safe_lang not in ((info or {}).get("subtitles") or {})
                and safe_lang in ((info or {}).get("automatic_captions") or {})
            )
        )
        return title, safe_lang, text, used_auto
