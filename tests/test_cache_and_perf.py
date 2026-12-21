"""Tests for Phase 1 concurrency, caching, singleflight, FFmpeg threads, and HTTP cache headers."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest

from downloader.cache import Singleflight, TTLCache
from downloader.job_store import JobStore
from downloader.media import build_remux_command, build_trim_command
from downloader.timeline_assets import extract_filmstrip_sprite, extract_waveform_from_media
from downloader.validation import validate_download_request, validate_media_url


def test_ttl_cache_expiry_lru_and_snapshot_isolation():
    now = [100.0]
    cache = TTLCache(ttl_seconds=10, max_entries=2, clock=lambda: now[0])

    original = {"nested": [1, 2]}
    cache.set("a", original)
    original["nested"].append(3)
    got_a = cache.get("a")
    assert got_a == {"nested": [1, 2]}
    got_a["nested"].append(99)
    assert cache.get("a") == {"nested": [1, 2]}

    cache.set("b", {"v": 2})
    # Touch "a" so "b" becomes least-recently used
    assert cache.get("a") is not None
    cache.set("c", {"v": 3})
    assert cache.get("b") is None
    assert cache.get("a") is not None
    assert cache.get("c") == {"v": 3}

    # Expire past TTL
    now[0] += 11.0
    assert cache.get("a") is None
    assert cache.get("c") is None
    assert len(cache) == 0


def test_singleflight_coalesces_threads_and_does_not_poison_on_error():
    sf = Singleflight()
    calls = 0
    calls_lock = threading.Lock()
    barrier = threading.Barrier(10)

    def _work():
        nonlocal calls
        with calls_lock:
            calls += 1
        time.sleep(0.05)
        return {"items": [1, 2, 3]}

    def _invoke(_):
        barrier.wait()
        return sf.do("shared-key", _work)

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(_invoke, range(10)))

    assert calls == 1
    assert all(r == {"items": [1, 2, 3]} for r in results)
    # Returned snapshots are independent copies
    results[0]["items"].append(4)
    assert results[1]["items"] == [1, 2, 3]

    # Failures propagate to waiters and clear the flight so retry succeeds
    fail_calls = 0
    fail_barrier = threading.Barrier(4)

    def _flaky():
        nonlocal fail_calls
        fail_calls += 1
        time.sleep(0.03)
        raise RuntimeError("boom")

    def _invoke_fail(_):
        fail_barrier.wait()
        with pytest.raises(RuntimeError, match="boom"):
            sf.do("flaky-key", _flaky)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_invoke_fail, range(4)))

    assert fail_calls == 1
    assert sf.do("flaky-key", lambda: {"ok": True}) == {"ok": True}


def test_job_store_queue_position_and_public_status_message(service):
    now = [1000.0]
    store = JobStore(clock=lambda: now[0])
    store.create("j1", {"status": "pending"})
    now[0] += 1.0
    store.create("j2", {"status": "pending"})
    now[0] += 1.0
    store.create("j3", {"status": "pending"})

    assert store.queue_position("j1") == 1
    assert store.queue_position("j2") == 2
    assert store.queue_position("j3") == 3
    assert store.queue_position("missing") == 0

    store.update("j1", status="downloading")
    assert store.queue_position("j1") == 0
    assert store.queue_position("j2") == 1
    assert store.queue_position("j3") == 2

    store.update("j1", status="completed")
    assert store.queue_position("j1") == 0

    # Verify MediaService.get_public_job exposes queue_position and user-facing label
    spec = validate_download_request(
        {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "mode": "video"},
        max_clip_duration=300,
        check_dns=False,
    )
    first = service.enqueue_download(spec, submit_async=False)
    time.sleep(0.01)
    second = service.enqueue_download(spec, submit_async=False)
    pub_first = service.get_public_job(first["job_id"])
    pub_second = service.get_public_job(second["job_id"])
    assert pub_first["queue_position"] == 1
    assert pub_second["queue_position"] == 2
    assert pub_second["stage_message"] == "Waiting in queue (#2)..."


def test_ffmpeg_commands_apply_thread_cap():
    trim_default = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.mp4",
        output_path="out.mp4",
        mode="video",
        cut_mode="accurate",
        ffmpeg_threads=0,
    )
    assert "-threads" not in trim_default

    trim_capped = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.mp4",
        output_path="out.mp4",
        mode="video",
        cut_mode="accurate",
        ffmpeg_threads=2,
    )
    assert trim_capped.count("-threads") == 2
    assert trim_capped[trim_capped.index("-threads") + 1] == "2"

    trim_fast = build_trim_command(
        ffmpeg_path="ffmpeg",
        input_path="in.mp4",
        output_path="out.mp4",
        mode="video",
        cut_mode="fast",
        ffmpeg_threads=2,
    )
    assert trim_fast.count("-threads") == 1

    remux_no_cap = build_remux_command(
        ffmpeg_path="ffmpeg",
        input_path="in.mkv",
        output_path="out.mp4",
        reencode=True,
        ffmpeg_threads=0,
    )
    assert "-threads" not in remux_no_cap

    remux_reencode = build_remux_command(
        ffmpeg_path="ffmpeg",
        input_path="in.mkv",
        output_path="out.mp4",
        reencode=True,
        ffmpeg_threads=2,
    )
    assert remux_reencode.count("-threads") == 2

    captured = []

    def _fake_subproc(cmd, **kwargs):
        captured.append(cmd)

        class _Res:
            returncode = 1
            stdout = b""
            stderr = b""

        return _Res()

    with patch("downloader.timeline_assets.subprocess.run", side_effect=_fake_subproc):
        extract_waveform_from_media("a.mp4", ffmpeg_path="ffmpeg", ffmpeg_threads=2)
        extract_filmstrip_sprite("a.mp4", Path("out.jpg"), ffmpeg_path="ffmpeg", duration=10.0, ffmpeg_threads=2)

    assert len(captured) == 2
    assert "-threads" in captured[0] and captured[0][captured[0].index("-threads") + 1] == "2"
    assert "-threads" in captured[1] and captured[1][captured[1].index("-threads") + 1] == "2"


def test_static_and_html_cache_control_headers(client, test_settings):
    html_resp = client.get("/")
    assert html_resp.status_code == 200
    assert html_resp.headers["Cache-Control"] == "no-cache"

    fallback_resp = client.get("/some-spa-route")
    assert fallback_resp.status_code == 404
    assert fallback_resp.headers["Cache-Control"] == "no-cache"
    assert b"noindex" in fallback_resp.data

    expected_static = f"public, max-age={test_settings.static_cache_max_age}"
    css_resp = client.get("/style.css")
    assert css_resp.status_code == 200
    assert css_resp.headers["Cache-Control"] == expected_static

    js_resp = client.get("/js/app.js")
    assert js_resp.status_code == 200
    assert js_resp.headers["Cache-Control"] == expected_static


def test_service_caches_info_reuses_in_run_job_and_caches_subtitles(service, fake_ytdlp_factory, tmp_path: Path):
    fake_info = {
        "id": "dQw4w9WgXcQ",
        "title": "Cached Demo",
        "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
        "uploader": "Channel",
        "duration": 120,
        "formats": [{"height": 720}],
        "is_live": False,
        "subtitles": {"en": [{"name": "English"}]},
    }
    invocations = 0

    def _factory(opts):
        nonlocal invocations
        invocations += 1
        return fake_ytdlp_factory(fake_info)(opts)

    url_long = validate_media_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ", check_dns=False)
    url_short = validate_media_url("https://youtu.be/dQw4w9WgXcQ", check_dns=False)

    with patch("downloader.service.yt_dlp.YoutubeDL", side_effect=_factory):
        info1 = service.fetch_info(url_long)
        info2 = service.fetch_info(url_short)
        tracks = service.fetch_subtitle_tracks(url_long)

    assert invocations == 1
    assert info1["title"] == "Cached Demo"
    assert info2["title"] == "Cached Demo"
    assert tracks == [{"lang": "en", "name": "English", "auto": False}]

    # run_job should skip pre-flight extract_info(download=False) because info_cache is warm
    spec = validate_download_request(
        {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "mode": "video",
            "quality": "720",
            "start_time": "00:05",
            "end_time": "00:20",
        },
        max_clip_duration=300,
        check_dns=False,
    )
    job = service.enqueue_download(spec, submit_async=False)
    job_id = job["job_id"]
    src_file = service.settings.download_dir / f"{job_id}_src.mp4"

    def _write_src(_url, _inst):
        src_file.write_bytes(b"src")

    def _fake_trim(**kwargs):
        assert kwargs["ffmpeg_threads"] == service.settings.ffmpeg_threads
        Path(kwargs["output_path"]).write_bytes(b"trimmed")
        return "accurate"

    dl_calls = []

    def _job_ytdlp_factory(opts):
        inst = fake_ytdlp_factory(fake_info, on_download=_write_src)(opts)
        orig = inst.extract_info.side_effect

        def _tracking(u, download=False):
            dl_calls.append(download)
            return orig(u, download=download)

        inst.extract_info.side_effect = _tracking
        return inst

    with (
        patch("downloader.service.get_ffmpeg_path", return_value="ffmpeg"),
        patch("downloader.service.yt_dlp.YoutubeDL", side_effect=_job_ytdlp_factory),
        patch("downloader.service.trim_media", side_effect=_fake_trim),
        patch(
            "downloader.service.analyze_media",
            return_value={"container": "mp4", "video_codec": "h264", "audio_codec": "aac", "duration": 15.0},
        ),
    ):
        service.run_job(job_id, spec)

    assert service.get_public_job(job_id)["status"] == "completed"
    # Only download=True ran; pre-flight download=False was served from info_cache!
    assert dl_calls == [True]

    # Subtitle content cache avoids re-downloading the same VTT across transcript & download
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nHello cache\n"
    with patch(
        "downloader.service.download_subtitle_content",
        return_value=("Cached Demo", "en", vtt, False),
    ) as mock_dl_sub:
        tx = service.fetch_transcript(url_long, lang="en")
        _t, _l, _f, raw = service.fetch_subtitle_file(url_short, lang="en", fmt="vtt")
        assert mock_dl_sub.call_count == 1
        assert tx["cues"][0]["text"] == "Hello cache"
        assert "Hello cache" in raw


def test_fetch_timeline_preview_coalesces_concurrent_requests(service):
    url = validate_media_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ", check_dns=False)
    calls = 0
    lock = threading.Lock()
    barrier = threading.Barrier(5)

    def _fake_gen(validated_url, *, settings, preview_store, ffmpeg_threads=None):
        nonlocal calls
        with lock:
            calls += 1
        assert ffmpeg_threads == service.settings.ffmpeg_threads
        time.sleep(0.05)
        payload = {
            "waveform": [0.2, 0.8],
            "waveform_source": "ffmpeg_audio",
            "filmstrip_url": None,
            "frame_count": 0,
            "frame_width": 160,
            "frame_height": 90,
            "duration": 10.0,
        }
        return preview_store.put(f"youtube:{validated_url.youtube_id}", payload)

    def _call(_):
        barrier.wait()
        return service.fetch_timeline_preview(url)

    with patch("downloader.service.generate_timeline_preview", side_effect=_fake_gen):
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(_call, range(5)))

    assert calls == 1
    assert all(r["waveform"] == [0.2, 0.8] for r in results)
