# RP Cut — YouTube Video Cutter & Universal Downloader

A hardened Flask + `yt-dlp` + `FFmpeg` + vanilla JS web application for trimming YouTube videos to exact timestamps and downloading clips or full media from **YouTube**, **Instagram**, **Facebook**, and **Spotify** (Spotify tracks are matched to official audio on YouTube).

## Architecture

Modular monolith keeping a single-process Gunicorn runtime (`--workers 1 --threads 8`) consistent with the in-memory `JobStore` and `SlidingWindowRateLimiter`:

```text
app.py                      Flask app factory, security headers (CSP/XFO/nosniff), static serving
api/index.py                Legacy compatibility shim exporting `api_bp`
downloader/
  config.py                 Env-driven immutable Settings dataclass
  validation.py             Host allowlist, SSRF public-IP checks, timestamp & request validators, filename sanitizer
  rate_limit.py             Thread-safe sliding-window per-IP rate limiter
  job_store.py              RLock-protected JobStore with deep-copied snapshots, TTL eviction & queue backpressure
  media.py                  FFmpeg/FFprobe discovery, media inspection, accurate/fast trim command builders
  providers.py              Redirect-safe Spotify scraper, yt-dlp option builder, error sanitizer
  reaper.py                 Background daemon cleaning expired jobs and orphaned temp files
  service.py                MediaService orchestrating metadata, range optimization, trimming & health checks
  routes.py                 Hardened `/api/*` REST blueprint
public/
  index.html, style.css     Studio dark editing workbench (zero external WebGL iframes)
  js/                       ES modules: utils.js, api.js, player.js, timeline.js, app.js
tests/                      Unit and Flask API test suite (pytest)
```

```mermaid
flowchart LR
  UI["Browser UI\n(YouTube IFrame + Trim Timeline)"] -->|POST /api/info| API["Flask API Blueprint\n(Validation + Rate Limit)"]
  UI -->|POST /api/download_job| API
  UI -->|GET /api/status/:id| API
  UI -->|GET /api/file/:id| API
  API --> SVC["MediaService\n(ThreadPoolExecutor)"]
  SVC --> STORE["Thread-safe JobStore\n(TTL + Backpressure)"]
  SVC --> DL["yt-dlp + Safe Spotify Scraper"]
  SVC --> FF["FFmpeg / FFprobe\n(Accurate or Fast Copy)"]
  REAPER["CleanupReaper Daemon"] --> STORE
  REAPER --> DISK["downloads/"]
  FF --> DISK
```

## Features

- **YouTube Cutter Workbench**: Embedded YouTube IFrame preview player, interactive dual-handle range slider (mouse, touch, and keyboard accessible), `HH:MM:SS` inputs, `Set` IN/OUT from live playhead, and **Preview Selection** auto-stop loop.
- **Formats & Qualities**: MP4 (`1080p`, `720p`, `480p`, `360p`), MP3 (`192 kbps`), and M4A (`192 kbps`).
- **Trim Engines**:
  - **Frame-Accurate (default)**: Re-encodes cleanly with `-ss` before `-i` and `-t <duration>` (`libx264`/`aac` for MP4, `libmp3lame` for MP3, `aac` for M4A).
  - **Fast Stream Copy**: Near-instant keyframe cut using `yt-dlp` range downloads and `-c copy`, automatically falling back to accurate re-encode if stream copy fails.
- **Multi-platform support**: YouTube, Instagram, Facebook, and Spotify (audio-matched on YouTube with resolved `.mp3`/`.m4a` mimetype persistence).
- **Production Hardening**:
  - Strict hostname allowlist + SSRF public-IP DNS verification + redirect-safe Spotify fetching (max 3 hops, 2 MB cap)
  - XSS-safe DOM rendering (strictly `textContent` / `createElement`) + CSP headers
  - Per-IP sliding-window rate limits (`429` + `Retry-After`)
  - Max clip duration, max full-download duration, max file size, and queue backpressure (`503`)
  - Background disk cleanup reaper + path traversal guards + UUID job ID validation
  - Non-root Docker image with healthcheck and single-worker threaded Gunicorn command

## API Endpoints

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | Basic liveness check |
| `GET` | `/api/health` | Reports `ffmpeg`, `ffprobe`, `active_jobs`, and configured limits |
| `POST` | `/api/info` | Fetches sanitized metadata (`{ "url": "..." }`) |
| `POST` | `/api/download_job` | Queues download/trim job (`url`, `mode`: `video`/`mp3`/`m4a`, `quality`: `1080`/`720`/`480`/`360`, optional `start_time`, `end_time`, `cut_mode`: `accurate`/`fast`) |
| `GET` | `/api/status/<job_id>` | Returns sanitized job state, progress percentage, stage message, and FFprobe health |
| `GET` | `/api/file/<job_id>` | Streams completed media as an attachment (RFC 5987 filename header) |
| `GET` | `/api/debug/ffmpeg` | Disabled unless `ENABLE_DEBUG_ENDPOINTS=true` |

## Configuration (Environment Variables)

| Variable | Default | Purpose |
| --- | --- | --- |
| `PORT` | `8080` | Listening port |
| `DOWNLOAD_DIR` | `./downloads` | Temporary media storage folder |
| `MAX_CLIP_DURATION_SECONDS` | `600` | Maximum allowed trimmed clip length (seconds) |
| `MAX_FULL_DOWNLOAD_SECONDS` | `3600` | Maximum full-video duration (seconds) |
| `MAX_FILE_SIZE_MB` | `500` | Maximum `yt-dlp` download size |
| `MAX_WORKERS` | `3` | Concurrent download/trim worker threads |
| `MAX_PENDING_JOBS` | `12` | Queue backpressure limit (`503` when exceeded) |
| `FILE_TTL_SECONDS` | `900` | Completed file retention before reaper cleanup |
| `JOB_TTL_SECONDS` | `1800` | Terminal job record TTL |
| `DELETE_AFTER_DOWNLOAD` | `false` | Delete file ~5s after streaming if `true` |
| `RATE_LIMIT_ENABLED` | `true` | Enable per-IP rate limiting |
| `INFO_RATE_LIMIT` / `DOWNLOAD_RATE_LIMIT` | `30` / `10` | Requests per 60s window |
| `TRUST_PROXY` | `false` | Trust `X-Forwarded-For` when behind a reverse proxy |
| `CORS_ORIGINS` | `""` | Comma-separated allowed origins (empty = same-origin only) |
| `ENABLE_DEBUG_ENDPOINTS` | `false` | Expose `/api/debug/ffmpeg` when `true` |

## Local Development

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
python install_ffmpeg.py   # or install ffmpeg via your OS package manager
python app.py              # http://localhost:8080
```

## Running Tests

```bash
pytest -v
```

## Docker

```bash
docker build -t rp-cut .
docker run -p 8080:8080 -e PORT=8080 rp-cut
```

> **Note on scaling**: Keep `--workers 1` when using the built-in in-memory `JobStore` and `SlidingWindowRateLimiter`. For horizontal multi-replica scaling, back jobs and rate limits with Redis + Celery and store finished clips in object storage (e.g., S3/R2).
