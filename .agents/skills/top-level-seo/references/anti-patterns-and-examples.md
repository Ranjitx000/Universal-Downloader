# SEO Implementation Examples (Happy Path, Hardened, Anti-Pattern)

## 1. Meta Tags & Canonical

### Anti-pattern (common bugs)
```html
<head>
  <title>Home</title>
  <meta name="description" content="Download videos free fast best #1 downloader youtube instagram tiktok facebook twitter">
  <meta name="robots" content="noindex">
  <link rel="canonical" href="http://localhost:8080/index.html">
</head>
```
Problems: vague title, keyword-stuffed description, accidental `noindex`, non-HTTPS localhost canonical pointing to `.html`.

### Corrected (happy path / production)
```html
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>YouTube Video Cutter &amp; Clip Downloader (MP4/MP3) | RP Cut</title>
  <meta name="description" content="Trim YouTube videos to exact timestamps and download HD MP4, MP3, or M4A clips. Frame-accurate FFmpeg cutting with live preview. No account required.">
  <meta name="robots" content="index, follow, max-image-preview:large">
  <link rel="canonical" href="https://YOUR_DOMAIN/">
</head>
```

## 2. Flask Route Serving `robots.txt`, `sitemap.xml`, `llms.txt`

### Anti-pattern (SPA fallback hijacks crawler files)
```python
@app.route("/<path:path>")
def serve_static(path):
    # Returns index.html (HTTP 200 HTML!) for /robots.txt and /sitemap.xml
    return send_from_directory("public", "index.html")
```

### Hardened production variant (env-driven base URL, explicit MIME types, no soft-404s)
```python
@app.route("/robots.txt")
def robots_txt():
    base = cfg.public_base_url.rstrip("/")
    lines = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /api/",
        "",
    ]
    if base:
        lines.append(f"Sitemap: {base}/sitemap.xml")
    return Response("\n".join(lines) + "\n", mimetype="text/plain; charset=utf-8")


@app.route("/sitemap.xml")
def sitemap_xml():
    base = cfg.public_base_url.rstrip("/")
    if not base:
        return jsonify({"error": "PUBLIC_BASE_URL not configured"}), 404
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f'  <url><loc>{escape(base)}/</loc><changefreq>weekly</changefreq><priority>1.0</priority></url>\n'
        '</urlset>\n'
    )
    return Response(xml, mimetype="application/xml; charset=utf-8")
```
Notes:
- Escapes `PUBLIC_BASE_URL` with XML escaping before interpolating.
- Never hardcodes `localhost` into production sitemaps.
- Keeps `/api/*` disallowed from crawling so bots do not trigger rate limits or scrape job statuses.

## 3. Visible HTML + Matching FAQ Schema

### Anti-pattern
Injecting hidden `FAQPage` JSON-LD for questions not rendered on the page, or adding fake `"aggregateRating": {"ratingValue": "4.9", "ratingCount": "18240"}`.

### Corrected
Render accessible `<details>/<summary>` Q&A visibly below the main tool workbench AND mirror those exact question/answer strings inside the page's JSON-LD `FAQPage` node.

## 4. Semantic Headings & Accessibility

### Anti-pattern
```html
<h1 class="tiny-card-label">Load a video URL to start cutting</h1>
<img src="banner.png">
<a href="/youtube-to-mp3">Click here</a>
```

### Corrected
```html
<h1>YouTube Video Cutter &amp; Clip Downloader</h1>
<img src="preview.webp" width="1200" height="630" alt="RP Cut timeline editor showing selected clip range" loading="lazy" decoding="async">
<a href="/youtube-to-mp3">YouTube to MP3 audio extractor</a>
```
Notice: the `<h1>` describes what the product *is* for search users rather than a transient empty-state instruction (`"Load a video URL to start cutting"`).
