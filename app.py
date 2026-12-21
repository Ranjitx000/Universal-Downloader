"""Flask application factory and production entrypoint."""

from __future__ import annotations

import logging
import mimetypes
import re
import uuid
from pathlib import Path

from flask import Flask, Response, g, jsonify, request, send_from_directory
from flask_cors import CORS

from downloader.config import Settings
from downloader.media import is_path_within
from downloader.rate_limit import RateLimitRule, SlidingWindowRateLimiter
from downloader.routes import create_api_blueprint
from downloader.service import MediaService

# Ensure ES module and CSS MIME types are accurate across platforms (notably Windows).
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)

CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://www.youtube.com https://s.ytimg.com",
    "frame-src https://www.youtube.com https://www.youtube-nocookie.com",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com data:",
    "img-src 'self' data: https://i.ytimg.com https://i9.ytimg.com https://*.ytimg.com "
    "https://*.ggpht.com https://*.cdninstagram.com https://*.fbcdn.net "
    "https://*.scdn.co https://i.scdn.co",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "frame-ancestors 'none'",
])


CACHEABLE_STATIC_EXTS = frozenset({
    ".js", ".mjs", ".css", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico", ".woff2", ".webmanifest",
})
PLACEHOLDER_ORIGIN = "https://example.com"

NOT_FOUND_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="robots" content="noindex">
<title>Page Not Found | RP Cut</title>
<style>
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #0F0F0F; color: #F1F1F1; font-family: Roboto, system-ui, sans-serif; }
  main { text-align: center; padding: 2rem; max-width: 440px; background: #181818; border: 1px solid rgba(255,255,255,0.1); border-radius: 12px; }
  h1 { margin: 0 0 0.5rem; font-size: 1.5rem; }
  p { margin: 0 0 1.25rem; color: #AAAAAA; font-size: 0.95rem; }
  a { display: inline-block; padding: 0.65rem 1.45rem; border-radius: 9999px; background: #FFFFFF; color: #0F0F0F; text-decoration: none; font-weight: 600; font-size: 0.9rem; }
  a:hover { background: #E5E5E5; }
</style>
</head>
<body>
<main>
  <h1>404 — Page not found</h1>
  <p>The page you requested does not exist on RP Cut.</p>
  <a href="/">Back to Video Cutter</a>
</main>
</body>
</html>
"""


def create_app(
    settings: Settings | None = None,
    *,
    service: MediaService | None = None,
    rate_limiter: SlidingWindowRateLimiter | None = None,
) -> Flask:
    """Build and configure the Flask application."""
    cfg = settings or Settings.from_env()
    static_dir = Path(cfg.static_dir).resolve()

    flask_app = Flask(__name__, static_folder=str(static_dir), static_url_path="")
    flask_app.config["MAX_CONTENT_LENGTH"] = 64 * 1024  # 64 KB JSON payloads max
    flask_app.config["JSON_SORT_KEYS"] = False

    if cfg.cors_origins:
        CORS(flask_app, resources={r"/api/*": {"origins": list(cfg.cors_origins)}})

    media_service = service or MediaService(cfg)
    limiter = rate_limiter or SlidingWindowRateLimiter(
        {
            "info": RateLimitRule(cfg.info_rate_limit, cfg.info_rate_window_seconds),
            "download": RateLimitRule(cfg.download_rate_limit, cfg.download_rate_window_seconds),
            "status": RateLimitRule(cfg.status_rate_limit, cfg.status_rate_window_seconds),
        }
    )

    flask_app.extensions["settings"] = cfg
    flask_app.extensions["media_service"] = media_service
    flask_app.extensions["rate_limiter"] = limiter

    flask_app.register_blueprint(
        create_api_blueprint(media_service, cfg, limiter),
        url_prefix="/api",
    )

    @flask_app.before_request
    def _assign_request_id():
        incoming = request.headers.get("X-Request-ID", "")
        g.request_id = incoming[:64] if incoming.isascii() and incoming.strip() else uuid.uuid4().hex[:16]

    @flask_app.after_request
    def _security_headers(response):
        response.headers.setdefault("X-Request-ID", getattr(g, "request_id", ""))
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        is_https = request.is_secure or (
            cfg.trust_proxy
            and request.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip().lower() == "https"
        )
        if is_https:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if not request.path.startswith("/api/") and response.status_code in {200, 304}:
            ext = Path(request.path).suffix.lower()
            if response.mimetype == "text/html" or ext in {".html", ".htm"}:
                response.headers["Cache-Control"] = "no-cache"
            elif ext in CACHEABLE_STATIC_EXTS:
                response.headers["Cache-Control"] = f"public, max-age={cfg.static_cache_max_age}"
        return response

    @flask_app.errorhandler(413)
    def _payload_too_large(_err):
        return jsonify({"error": "Request payload is too large."}), 413

    def _render_index_html() -> Response:
        index_path = static_dir / "index.html"
        html = index_path.read_text(encoding="utf-8")
        if cfg.public_base_url:
            html = html.replace(PLACEHOLDER_ORIGIN, cfg.public_base_url)
        else:
            # Strip placeholder origin from live responses when PUBLIC_BASE_URL is unset
            html = re.sub(r'\s*<link rel="canonical" href="https://example\.com/">', "", html)
            html = re.sub(r'\s*<meta property="og:url" content="https://example\.com/">', "", html)
            html = html.replace(f"{PLACEHOLDER_ORIGIN}/og-image.png", "/og-image.png")
            html = html.replace(f"{PLACEHOLDER_ORIGIN}/", "/")
            html = html.replace(PLACEHOLDER_ORIGIN, "")
        resp = Response(html, mimetype="text/html; charset=utf-8")
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    def _render_404() -> Response:
        resp = Response(NOT_FOUND_HTML, status=404, mimetype="text/html; charset=utf-8")
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @flask_app.errorhandler(404)
    def _not_found(err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Endpoint not found."}), 404
        return _render_404()

    @flask_app.errorhandler(500)
    def _internal_error(_err):
        return jsonify({"error": "Internal server error."}), 500

    @flask_app.route("/health")
    def health():
        return jsonify({"status": "ok"}), 200

    @flask_app.route("/favicon.ico")
    def favicon():
        return "", 204

    @flask_app.route("/robots.txt")
    def robots_txt():
        robots_path = static_dir / "robots.txt"
        if not robots_path.is_file():
            return Response("User-agent: *\nAllow: /\nDisallow: /api/\n", mimetype="text/plain; charset=utf-8")
        text = robots_path.read_text(encoding="utf-8")
        if cfg.public_base_url:
            text = text.replace(PLACEHOLDER_ORIGIN, cfg.public_base_url)
        else:
            lines = [
                ln for ln in text.splitlines()
                if PLACEHOLDER_ORIGIN not in ln and not ln.lower().startswith("sitemap:")
            ]
            text = "\n".join(lines).rstrip() + "\n"
        resp = Response(text, mimetype="text/plain; charset=utf-8")
        resp.headers["Cache-Control"] = "public, max-age=3600"
        return resp

    @flask_app.route("/sitemap.xml")
    def sitemap_xml():
        if not cfg.public_base_url:
            return Response(
                "Sitemap unavailable until PUBLIC_BASE_URL is configured.\n",
                status=404,
                mimetype="text/plain; charset=utf-8",
            )
        sitemap_path = static_dir / "sitemap.xml"
        if not sitemap_path.is_file():
            return _render_404()
        xml_text = sitemap_path.read_text(encoding="utf-8").replace(PLACEHOLDER_ORIGIN, cfg.public_base_url)
        resp = Response(xml_text, mimetype="application/xml; charset=utf-8")
        resp.headers["Cache-Control"] = "public, max-age=3600"
        return resp

    @flask_app.route("/llms.txt")
    def llms_txt():
        llms_path = static_dir / "llms.txt"
        if not llms_path.is_file():
            return _render_404()
        text = llms_path.read_text(encoding="utf-8")
        if cfg.public_base_url:
            text = text.replace(PLACEHOLDER_ORIGIN, cfg.public_base_url)
        else:
            text = text.replace(f"{PLACEHOLDER_ORIGIN}/", "/")
        resp = Response(text, mimetype="text/plain; charset=utf-8")
        resp.headers["Cache-Control"] = "public, max-age=3600"
        return resp

    @flask_app.route("/")
    def home():
        return _render_index_html()

    @flask_app.route("/<path:path>")
    def serve_static(path: str):
        if path.startswith("api/"):
            return jsonify({"error": "Endpoint not found."}), 404
        if path in {"index.html", "index.htm"}:
            return _render_index_html()
        target = (static_dir / path).resolve()
        if is_path_within(target, static_dir) and target.is_file():
            resp = send_from_directory(str(static_dir), path, conditional=True)
            ext = target.suffix.lower()
            if ext in {".html", ".htm"}:
                resp.headers["Cache-Control"] = "no-cache"
            elif ext in CACHEABLE_STATIC_EXTS:
                resp.headers["Cache-Control"] = f"public, max-age={cfg.static_cache_max_age}"
            return resp
        return _render_404()

    return flask_app


app = create_app()

if __name__ == "__main__":
    _cfg = app.extensions["settings"]
    app.run(host="0.0.0.0", port=_cfg.port, debug=False)
