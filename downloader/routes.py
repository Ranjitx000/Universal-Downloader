"""Flask API blueprint with validation, rate limiting, and hardened responses."""

from __future__ import annotations

import logging
from urllib.parse import quote

from flask import Blueprint, Response, after_this_request, jsonify, request, send_file

from .config import Settings
from .job_store import JobStoreCapacityError
from .media import get_ffmpeg_path, get_ffprobe_path
from .providers import sanitize_provider_error
from .rate_limit import SlidingWindowRateLimiter
from .service import MediaService
from .validation import (
    ValidationError,
    sanitize_filename,
    validate_download_request,
    validate_job_id,
    validate_media_url,
)

logger = logging.getLogger(__name__)


def _client_ip(settings: Settings) -> str:
    if settings.trust_proxy:
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded:
            return forwarded.split(",", 1)[0].strip()
    return request.remote_addr or "unknown"


def _rate_limit_response(limit: int, retry_after: int):
    resp = jsonify({
        "error": f"Rate limit exceeded. Please wait {retry_after}s and try again."
    })
    resp.status_code = 429
    resp.headers["Retry-After"] = str(retry_after)
    resp.headers["X-RateLimit-Limit"] = str(limit)
    resp.headers["X-RateLimit-Remaining"] = "0"
    return resp


def _enforce_rate_limit(bucket: str, limiter: SlidingWindowRateLimiter, settings: Settings):
    if not settings.rate_limit_enabled:
        return None
    result = limiter.check(bucket, _client_ip(settings))
    if not result.allowed:
        return _rate_limit_response(result.limit, result.retry_after_seconds)
    return None


def create_api_blueprint(
    service: MediaService,
    settings: Settings,
    rate_limiter: SlidingWindowRateLimiter,
) -> Blueprint:
    """Create the `/api` Flask Blueprint bound to injected service dependencies."""
    bp = Blueprint("api", __name__)

    @bp.route("/health", methods=["GET"])
    def health_check():
        return jsonify(service.get_health()), 200

    @bp.route("/debug/ffmpeg", methods=["GET"])
    def debug_ffmpeg():
        if not settings.enable_debug_endpoints:
            return jsonify({"error": "Not found"}), 404
        return jsonify({
            "ffmpeg": get_ffmpeg_path(),
            "ffprobe": get_ffprobe_path(),
        }), 200

    @bp.route("/info", methods=["POST"])
    def get_video_info():
        limited = _enforce_rate_limit("info", rate_limiter, settings)
        if limited is not None:
            return limited

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400

        try:
            validated_url = validate_media_url(
                data.get("url", ""),
                check_dns=not settings.allow_unsafe_local_dns,
            )
            info = service.fetch_info(validated_url)
            return jsonify(info), 200
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            logger.warning("Metadata lookup failed: %s", exc)
            return jsonify({"error": sanitize_provider_error(exc)}), 502

    @bp.route("/download_job", methods=["POST"])
    def start_download_job():
        limited = _enforce_rate_limit("download", rate_limiter, settings)
        if limited is not None:
            return limited

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400

        try:
            spec = validate_download_request(
                data,
                max_clip_duration=settings.max_clip_duration_seconds,
                max_gif_duration=settings.max_gif_duration_seconds,
                check_dns=not settings.allow_unsafe_local_dns,
            )
            job = service.enqueue_download(spec)
            return jsonify({
                "job_id": job["job_id"],
                "status": job["status"],
                "mode": job["mode"],
                "platform": job["platform"],
            }), 202
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400
        except JobStoreCapacityError as exc:
            return jsonify({"error": str(exc)}), 503
        except Exception as exc:
            logger.exception("Failed to enqueue job: %s", exc)
            return jsonify({"error": "Unable to start download job."}), 500

    @bp.route("/status/<job_id>", methods=["GET"])
    def get_job_status(job_id: str):
        limited = _enforce_rate_limit("status", rate_limiter, settings)
        if limited is not None:
            return limited

        try:
            normalized_id = validate_job_id(job_id)
        except ValidationError:
            return jsonify({"error": "Invalid job ID."}), 400

        job = service.get_public_job(normalized_id)
        if job is None:
            return jsonify({"error": "Job not found or expired."}), 404
        return jsonify(job), 200

    @bp.route("/file/<job_id>", methods=["GET"])
    def get_file(job_id: str):
        limited = _enforce_rate_limit("status", rate_limiter, settings)
        if limited is not None:
            return limited

        try:
            normalized_id = validate_job_id(job_id)
        except ValidationError:
            return jsonify({"error": "Invalid job ID."}), 400

        resolved = service.resolve_download_file(normalized_id)
        if resolved is None:
            return jsonify({"error": "File not ready or expired."}), 404

        file_path, ext, mimetype, job = resolved
        stem = sanitize_filename(job.get("title"), fallback="media")
        if job.get("is_trimmed"):
            stem = sanitize_filename(f"{stem}_clip", fallback="media_clip")
        download_name = f"{stem}{ext}"

        @after_this_request
        def _maybe_cleanup(response):
            if response.status_code in {200, 206}:
                service.schedule_file_cleanup(normalized_id, file_path)
            return response

        response = send_file(
            str(file_path),
            as_attachment=True,
            download_name=download_name,
            mimetype=mimetype,
            conditional=True,
        )
        # RFC 5987 Content-Disposition: pure-ASCII fallback + UTF-8 filename*
        ascii_stem = stem.encode("ascii", "ignore").decode("ascii").strip(" ._-") or "media"
        ascii_name = f"{ascii_stem}{ext}"
        response.headers["Content-Disposition"] = (
            f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(download_name)}'
        )
        return response

    @bp.route("/subtitles/tracks", methods=["POST"])
    def subtitle_tracks():
        limited = _enforce_rate_limit("info", rate_limiter, settings)
        if limited is not None:
            return limited

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400

        try:
            validated_url = validate_media_url(
                data.get("url", ""),
                check_dns=not settings.allow_unsafe_local_dns,
            )
            tracks = service.fetch_subtitle_tracks(validated_url)
            return jsonify({"tracks": tracks}), 200
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            logger.warning("Subtitle track lookup failed: %s", exc)
            return jsonify({"error": sanitize_provider_error(exc)}), 502

    @bp.route("/subtitles/transcript", methods=["POST"])
    def subtitle_transcript():
        limited = _enforce_rate_limit("info", rate_limiter, settings)
        if limited is not None:
            return limited

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400

        raw_auto = data.get("auto")
        auto_flag = raw_auto if isinstance(raw_auto, bool) else None
        try:
            validated_url = validate_media_url(
                data.get("url", ""),
                check_dns=not settings.allow_unsafe_local_dns,
            )
            result = service.fetch_transcript(
                validated_url,
                lang=str(data.get("lang", "en")),
                auto=auto_flag,
            )
            return jsonify(result), 200
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            logger.warning("Transcript fetch failed: %s", exc)
            return jsonify({"error": sanitize_provider_error(exc)}), 502

    @bp.route("/subtitles/download", methods=["POST"])
    def subtitle_download():
        limited = _enforce_rate_limit("download", rate_limiter, settings)
        if limited is not None:
            return limited

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400

        raw_auto = data.get("auto")
        auto_flag = raw_auto if isinstance(raw_auto, bool) else None
        try:
            validated_url = validate_media_url(
                data.get("url", ""),
                check_dns=not settings.allow_unsafe_local_dns,
            )
            title, lang, fmt, text = service.fetch_subtitle_file(
                validated_url,
                lang=str(data.get("lang", "en")),
                fmt=str(data.get("format", "srt")),
                auto=auto_flag,
            )
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            logger.warning("Subtitle download failed: %s", exc)
            return jsonify({"error": sanitize_provider_error(exc)}), 502

        stem = sanitize_filename(f"{title}_{lang}", fallback=f"subtitles_{lang}")
        download_name = f"{stem}.{fmt}"
        ascii_stem = stem.encode("ascii", "ignore").decode("ascii").strip(" ._-") or f"subtitles_{lang}"
        ascii_name = f"{ascii_stem}.{fmt}"
        mime = "text/vtt; charset=utf-8" if fmt == "vtt" else "application/x-subrip; charset=utf-8"
        resp = Response(text, mimetype=mime)
        resp.headers["Content-Disposition"] = (
            f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(download_name)}'
        )
        return resp

    @bp.route("/timeline_preview", methods=["POST"])
    def timeline_preview():
        limited = _enforce_rate_limit("info", rate_limiter, settings)
        if limited is not None:
            return limited

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400

        try:
            validated_url = validate_media_url(
                data.get("url", ""),
                check_dns=not settings.allow_unsafe_local_dns,
            )
            preview = service.fetch_timeline_preview(validated_url)
            return jsonify(preview), 200
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            logger.warning("Timeline preview generation failed: %s", exc)
            return jsonify({"error": sanitize_provider_error(exc)}), 502

    @bp.route("/timeline_sprite/<token>", methods=["GET"])
    def timeline_sprite(token: str):
        limited = _enforce_rate_limit("status", rate_limiter, settings)
        if limited is not None:
            return limited

        try:
            normalized_token = validate_job_id(token)
        except ValidationError:
            return jsonify({"error": "Invalid preview token."}), 400

        sprite_path = service.resolve_timeline_sprite(normalized_token)
        if sprite_path is None:
            return jsonify({"error": "Preview sprite not found or expired."}), 404

        response = send_file(str(sprite_path), mimetype="image/jpeg", conditional=True)
        response.headers["Cache-Control"] = "private, max-age=900"
        return response

    return bp
