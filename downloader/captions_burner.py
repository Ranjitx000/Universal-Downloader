"""Styled ASS subtitle generation using pysubs2 for burned-in Shorts/Reels captions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pysubs2

from .subtitles import parse_subtitle_cues

SUPPORTED_CAPTION_STYLES: frozenset[str] = frozenset({"bold", "highlight", "minimal"})


def _chunk_text_for_shorts(text: str, *, max_words_per_chunk: int = 7) -> list[str]:
    """Break a long caption cue into punchy short phrases for vertical/social video."""
    words = text.split()
    if len(words) <= max_words_per_chunk:
        return [text.strip()]
    chunks: list[str] = []
    for i in range(0, len(words), max_words_per_chunk):
        chunks.append(" ".join(words[i : i + max_words_per_chunk]))
    return chunks


def _wrap_two_lines(text: str, *, max_chars: int = 24) -> str:
    """Wrap phrase across at most two balanced lines using ASS newline `\\N`."""
    if len(text) <= max_chars:
        return text
    words = text.split()
    if len(words) <= 1:
        return text
    best_split = len(words) // 2
    line1 = " ".join(words[:best_split])
    line2 = " ".join(words[best_split:])
    return f"{line1}\\N{line2}"


def _build_style(style_name: str, *, play_res_x: int, play_res_y: int) -> pysubs2.SSAStyle:
    is_vertical = play_res_y > play_res_x
    base_size = int(round(play_res_y * (0.048 if is_vertical else 0.056)))
    font_size = max(24, min(72, base_size))
    margin_v = int(round(play_res_y * (0.14 if is_vertical else 0.08)))
    margin_lr = int(round(play_res_x * 0.07))

    style = pysubs2.SSAStyle()
    style.fontname = "DejaVu Sans"
    style.fontsize = font_size
    style.bold = True
    style.alignment = pysubs2.Alignment.BOTTOM_CENTER
    style.marginl = margin_lr
    style.marginr = margin_lr
    style.marginv = margin_v

    if style_name == "highlight":
        # Solid dark box with bright white text & coral secondary accent
        style.primarycolor = pysubs2.Color(255, 255, 255, 0)
        style.outlinecolor = pysubs2.Color(15, 23, 42, 40)
        style.backcolor = pysubs2.Color(225, 29, 72, 0)
        style.borderstyle = 3
        style.outline = max(6, int(round(font_size * 0.18)))
        style.shadow = 0
    elif style_name == "minimal":
        style.bold = False
        style.primarycolor = pysubs2.Color(248, 250, 252, 0)
        style.outlinecolor = pysubs2.Color(11, 15, 25, 32)
        style.backcolor = pysubs2.Color(0, 0, 0, 128)
        style.borderstyle = 1
        style.outline = max(2, int(round(font_size * 0.05)))
        style.shadow = 1
    else:
        # "bold" Shorts/Reels style: punchy white text, thick dark stroke, crisp shadow
        style.primarycolor = pysubs2.Color(255, 255, 255, 0)
        style.outlinecolor = pysubs2.Color(0, 0, 0, 0)
        style.backcolor = pysubs2.Color(0, 0, 0, 96)
        style.borderstyle = 1
        style.outline = max(3, int(round(font_size * 0.09)))
        style.shadow = 2

    return style


def build_styled_ass_file(
    subtitle_text: str,
    output_path: str | Path,
    *,
    style_name: str = "bold",
    play_res_x: int = 1280,
    play_res_y: int = 720,
    clip_start: float | None = None,
    clip_end: float | None = None,
    playback_speed: float = 1.0,
) -> int:
    """Convert raw VTT/SRT text into a styled ASS file aligned to the trimmed/sped clip.

    Returns the number of dialogue events written.
    """
    cues = parse_subtitle_cues(subtitle_text)
    if not cues:
        return 0

    chosen_style = style_name if style_name in SUPPORTED_CAPTION_STYLES else "bold"
    subs = pysubs2.SSAFile()
    subs.info["PlayResX"] = str(play_res_x)
    subs.info["PlayResY"] = str(play_res_y)
    subs.info["WrapStyle"] = "0"
    subs.styles["RPCut"] = _build_style(chosen_style, play_res_x=play_res_x, play_res_y=play_res_y)

    eff_start = 0.0 if clip_start is None else max(0.0, float(clip_start))
    eff_end = float(clip_end) if clip_end is not None else None
    speed = playback_speed if playback_speed > 0 else 1.0
    is_vertical = play_res_y > play_res_x
    max_words = 5 if is_vertical else 9
    max_chars = 18 if is_vertical else 34

    event_count = 0
    for cue in cues:
        c_start = float(cue["start"])
        c_end = float(cue["end"])
        if c_end <= eff_start:
            continue
        if eff_end is not None and c_start >= eff_end:
            continue

        local_start = max(0.0, c_start - eff_start) / speed
        local_end = (min(eff_end, c_end) - eff_start if eff_end is not None else c_end - eff_start) / speed
        if local_end - local_start < 0.08:
            continue

        phrases = _chunk_text_for_shorts(cue["text"], max_words_per_chunk=max_words)
        if chosen_style == "bold" and is_vertical:
            phrases = [p.upper() for p in phrases]
        total_chars = max(1, sum(len(p) for p in phrases))
        cursor = local_start

        for idx, phrase in enumerate(phrases):
            share = (local_end - local_start) * (len(phrase) / total_chars)
            seg_end = local_end if idx == len(phrases) - 1 else min(local_end, cursor + share)
            if seg_end <= cursor:
                continue
            wrapped = _wrap_two_lines(phrase, max_chars=max_chars)
            event = pysubs2.SSAEvent(
                start=int(round(cursor * 1000)),
                end=int(round(seg_end * 1000)),
                text=wrapped,
                style="RPCut",
            )
            subs.events.append(event)
            event_count += 1
            cursor = seg_end

    if event_count == 0:
        return 0

    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    subs.save(str(dest), encoding="utf-8")
    return event_count


def escape_ffmpeg_ass_path(path: str | Path) -> str:
    """Escape a filesystem path for FFmpeg's `ass=` filter on Windows and POSIX."""
    posix = Path(path).resolve().as_posix()
    # Escape backslashes, colons (Windows drive letter), single quotes, and commas.
    return (
        posix.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace(",", "\\,")
    )
