"""Tests for SEO endpoints, dynamic PUBLIC_BASE_URL injection, JSON-LD, assets, and real 404s."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from app import create_app
from downloader.config import Settings


def _extract_jsonld(html: str) -> dict:
    match = re.search(
        r'<script type="application/ld\+json">\s*(.*?)\s*</script>',
        html,
        flags=re.DOTALL,
    )
    assert match is not None, "Missing JSON-LD block"
    return json.loads(match.group(1))


def test_seo_routes_without_public_base_url(client):
    home = client.get("/")
    assert home.status_code == 200
    html = home.get_data(as_text=True)
    # Never leak example.com placeholder origin in live HTML when PUBLIC_BASE_URL is unset
    assert "example.com" not in html
    assert '<link rel="canonical"' not in html
    assert 'property="og:url"' not in html
    assert '<h1 id="hero-title"' in html

    data = _extract_jsonld(html)
    assert data["@context"] == "https://schema.org"
    types = {node["@type"] for node in data["@graph"]}
    assert types == {"WebSite", "WebApplication"}
    # No deprecated/ineligible schema types or fabricated ratings
    assert "HowTo" not in types
    assert "FAQPage" not in types
    assert "aggregateRating" not in html

    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert "text/plain" in robots.content_type
    robots_text = robots.get_data(as_text=True)
    assert "Disallow: /api/" in robots_text
    assert "OAI-SearchBot" in robots_text
    assert "Claude-SearchBot" in robots_text
    assert "PerplexityBot" in robots_text
    assert "example.com" not in robots_text
    assert "sitemap:" not in robots_text.lower()

    # Sitemap returns 404 when no canonical domain is configured
    assert client.get("/sitemap.xml").status_code == 404

    llms = client.get("/llms.txt")
    assert llms.status_code == 200
    assert "example.com" not in llms.get_data(as_text=True)

    # Real 404 instead of soft-404 catch-all 200
    missing = client.get("/does-not-exist")
    assert missing.status_code == 404
    assert "noindex" in missing.get_data(as_text=True)


def test_seo_routes_with_public_base_url_and_hsts(tmp_path: Path):
    cfg = Settings(
        download_dir=(tmp_path / "downloads").resolve(),
        static_dir=(Path(__file__).resolve().parent.parent / "public"),
        start_reaper=False,
        public_base_url="https://rpcut.mysite.org",
        trust_proxy=True,
    )
    app = create_app(cfg)
    app.config["TESTING"] = True
    try:
        with app.test_client() as test_client:
            home = test_client.get("/", headers={"X-Forwarded-Proto": "https"})
            assert home.status_code == 200
            assert home.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"
            html = home.get_data(as_text=True)
            assert '<link rel="canonical" href="https://rpcut.mysite.org/">' in html
            assert '<meta property="og:url" content="https://rpcut.mysite.org/">' in html
            assert '<meta property="og:image" content="https://rpcut.mysite.org/og-image.png">' in html
            assert "example.com" not in html

            data = _extract_jsonld(html)
            app_node = next(n for n in data["@graph"] if n["@type"] == "WebApplication")
            assert app_node["url"] == "https://rpcut.mysite.org/"
            assert app_node["image"] == "https://rpcut.mysite.org/og-image.png"

            robots = test_client.get("/robots.txt")
            assert robots.status_code == 200
            assert "Sitemap: https://rpcut.mysite.org/sitemap.xml" in robots.get_data(as_text=True)

            sitemap = test_client.get("/sitemap.xml")
            assert sitemap.status_code == 200
            assert "application/xml" in sitemap.content_type
            xml_text = sitemap.get_data(as_text=True)
            root = ET.fromstring(xml_text)
            assert "https://rpcut.mysite.org/" in xml_text
            assert root.tag.endswith("urlset")

            llms = test_client.get("/llms.txt")
            assert llms.status_code == 200
            assert "https://rpcut.mysite.org/" in llms.get_data(as_text=True)

            # Plain HTTP request omits HSTS header
            http_resp = test_client.get("/health")
            assert "Strict-Transport-Security" not in http_resp.headers
    finally:
        svc = app.extensions["media_service"]
        svc.executor.shutdown(wait=False)
        svc.preview_executor.shutdown(wait=False)


def test_seo_brand_assets_served(client):
    for route, mime_hint in (
        ("/favicon.svg", "svg"),
        ("/apple-touch-icon.png", "image/png"),
        ("/og-image.png", "image/png"),
        ("/site.webmanifest", "manifest"),
    ):
        resp = client.get(route)
        assert resp.status_code == 200, f"{route} returned {resp.status_code}"
        assert mime_hint in resp.content_type.lower() or mime_hint in route
