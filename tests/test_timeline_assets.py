"""Tests for numpy audio waveform computation, Pillow sprite stitching, and preview endpoints."""

from __future__ import annotations

import uuid
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from downloader.timeline_assets import (
    TimelinePreviewStore,
    compute_waveform_peaks,
    stitch_filmstrip_sprite,
)


def test_compute_waveform_peaks_normalizes_and_handles_edge_cases():
    assert compute_waveform_peaks(b"") == []
    assert compute_waveform_peaks(b"\x00") == []

    # Silent PCM produces minimum floor values cleanly
    silence = np.zeros(8000, dtype="<i2").tobytes()
    silent_peaks = compute_waveform_peaks(silence, buckets=20)
    assert len(silent_peaks) == 20
    assert all(p == 0.06 for p in silent_peaks)

    # Half quiet, half loud sine wave should reflect higher peak energy in second half
    t = np.linspace(0, 1, 8000, endpoint=False)
    quiet = (np.sin(2 * np.pi * 220 * t[:4000]) * 1000).astype("<i2")
    loud = (np.sin(2 * np.pi * 220 * t[4000:]) * 20000).astype("<i2")
    pcm = np.concatenate([quiet, loud]).tobytes()
    peaks = compute_waveform_peaks(pcm, buckets=40)
    assert len(peaks) == 40
    assert all(0.06 <= p <= 1.0 for p in peaks)
    assert sum(peaks[20:]) > sum(peaks[:20]) * 5


def test_stitch_filmstrip_sprite_creates_expected_dimensions(tmp_path: Path):
    frames = []
    for idx, color in enumerate(((255, 0, 0), (0, 255, 0), (0, 0, 255))):
        img_path = tmp_path / f"f_{idx}.jpg"
        Image.new("RGB", (320, 180), color).save(img_path, format="JPEG")
        frames.append(img_path)

    output = tmp_path / "sprite.jpg"
    count = stitch_filmstrip_sprite(frames, output, frame_width=160, frame_height=90)
    assert count == 3
    assert output.is_file()
    with Image.open(output) as sprite:
        assert sprite.size == (480, 90)


def test_timeline_preview_store_and_api_endpoints(client, service):
    token = str(uuid.uuid4())
    sprite_path = service.preview_store.preview_dir / f"{token}.jpg"
    Image.new("RGB", (320, 90), (20, 40, 80)).save(sprite_path, format="JPEG")

    payload = {
        "waveform": [0.1, 0.5, 0.9],
        "waveform_source": "ffmpeg_audio",
        "filmstrip_url": f"/api/timeline_sprite/{token}",
        "frame_count": 2,
        "frame_width": 160,
        "frame_height": 90,
        "duration": 60.0,
    }
    service.preview_store.put("youtube:dQw4w9WgXcQ", payload, sprite_token=token, sprite_path=sprite_path)

    # Preview endpoint returns cached payload cleanly
    with patch("downloader.service.generate_timeline_preview", return_value=payload):
        resp = client.post(
            "/api/timeline_preview",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
        )
    assert resp.status_code == 200
    assert resp.get_json()["waveform"] == [0.1, 0.5, 0.9]
    assert resp.get_json()["filmstrip_url"] == f"/api/timeline_sprite/{token}"

    # Sprite endpoint serves JPEG and blocks invalid tokens
    sprite_resp = client.get(f"/api/timeline_sprite/{token}")
    assert sprite_resp.status_code == 200
    assert sprite_resp.mimetype == "image/jpeg"
    assert client.get("/api/timeline_sprite/not-a-uuid").status_code == 400
    assert client.get(f"/api/timeline_sprite/{uuid.uuid4()}").status_code == 404

    # SSRF validation blocks disallowed hosts
    assert client.post("/api/timeline_preview", json={"url": "https://evil.example/video"}).status_code == 400

    # Store eviction removes expired sprites from disk
    store = TimelinePreviewStore(service.preview_store.preview_dir, ttl_seconds=1, max_entries=1)
    t2 = str(uuid.uuid4())
    p2 = store.preview_dir / f"{t2}.jpg"
    p2.write_bytes(b"fake")
    store.put("k2", {"waveform": []}, sprite_token=t2, sprite_path=p2)
    assert store.evict_expired(now=9999999999.0) == 1
    assert not p2.exists()
