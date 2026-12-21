"""Tests for subtitle track extraction, VTT/SRT cue parsing, and subtitle API endpoints."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from downloader.subtitles import (
    extract_subtitle_tracks,
    parse_subtitle_cues,
    validate_subtitle_format,
    validate_subtitle_lang,
)
from downloader.validation import ValidationError


def test_validate_subtitle_lang_and_format():
    assert validate_subtitle_lang("en-US") == "en-US"
    assert validate_subtitle_format("VTT") == "vtt"
    assert validate_subtitle_format("srt") == "srt"

    for bad_lang in ("../en", "en;rm -rf", "a" * 30, ""):
        with pytest.raises(ValidationError):
            validate_subtitle_lang(bad_lang)

    with pytest.raises(ValidationError):
        validate_subtitle_format("ass")


def test_extract_subtitle_tracks_prioritizes_manual_english():
    info = {
        "subtitles": {
            "fr": [{"name": "French"}],
            "en": [{"name": "English"}],
            "live_chat": [{"name": "Chat"}],
        },
        "automatic_captions": {
            "en": [{"name": "English (auto)"}],
            "es": [{"name": "Spanish"}],
        },
    }
    tracks = extract_subtitle_tracks(info)
    assert tracks[0] == {"lang": "en", "name": "English", "auto": False}
    assert tracks[1] == {"lang": "fr", "name": "French", "auto": False}
    assert any(t["lang"] == "en" and t["auto"] is True for t in tracks)
    assert all(t["lang"] != "live_chat" for t in tracks)


def test_parse_subtitle_cues_vtt_and_srt_dedup():
    vtt = """WEBVTT

00:00:01.000 --> 00:00:03.500
<c>Hello</c> <i>world</i>

00:00:01.050 --> 00:00:04.000
Hello world and welcome

00:00:04.000 --> 00:00:06.000
Hello world and welcome

00:00:06.500 --> 00:00:09.000
Second &amp; final line
"""
    cues = parse_subtitle_cues(vtt)
    assert len(cues) == 2
    assert cues[0] == {"start": 1.0, "end": 4.0, "text": "Hello world and welcome"}
    assert cues[1] == {"start": 6.5, "end": 9.0, "text": "Second & final line"}

    srt = """1
00:01:00,000 --> 00:01:02,500
SRT cue text
"""
    assert parse_subtitle_cues(srt) == [{"start": 60.0, "end": 62.5, "text": "SRT cue text"}]


def test_subtitle_api_endpoints(client, service):
    fake_vtt = "WEBVTT\n\n00:00:05.000 --> 00:00:08.000\nDemo keyword line\n"

    with patch.object(
        service,
        "fetch_subtitle_tracks",
        return_value=[{"lang": "en", "name": "English", "auto": False}],
    ):
        tracks_resp = client.post(
            "/api/subtitles/tracks",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
        )
    assert tracks_resp.status_code == 200
    assert tracks_resp.get_json()["tracks"][0]["lang"] == "en"

    with patch(
        "downloader.service.download_subtitle_content",
        return_value=("Demo Video", "en", fake_vtt, False),
    ):
        tx_resp = client.post(
            "/api/subtitles/transcript",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "lang": "en"},
        )
    assert tx_resp.status_code == 200
    assert tx_resp.get_json()["cues"][0]["text"] == "Demo keyword line"

    with patch(
        "downloader.service.download_subtitle_content",
        return_value=("Demo Video", "en", "1\n00:00:05,000 --> 00:00:08,000\nHello\n", False),
    ):
        dl_resp = client.post(
            "/api/subtitles/download",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "lang": "en", "format": "srt"},
        )
    assert dl_resp.status_code == 200
    assert "application/x-subrip" in dl_resp.headers["Content-Type"]
    assert ".srt" in dl_resp.headers["Content-Disposition"]
    assert b"Hello" in dl_resp.data

    bad_lang = client.post(
        "/api/subtitles/transcript",
        json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "lang": "../bad"},
    )
    assert bad_lang.status_code == 400
