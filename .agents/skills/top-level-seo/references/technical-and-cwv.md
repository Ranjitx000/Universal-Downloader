# Technical SEO & Core Web Vitals

Load this reference when fixing crawlability, indexation, canonicalization, SPA/Flask routing, HTTP headers, or Core Web Vitals.

## 1. Crawlability & Indexation Checklist

- **`robots.txt`** served at `/robots.txt` (`Content-Type: text/plain; charset=utf-8`, HTTP `200`):
  - Allow public pages and static CSS/JS/image assets required for rendering.
  - Disallow private/ephemeral endpoints (`/api/`, `/admin/`, `/status/`, `/file/`).
  - Include `Sitemap: https://<domain>/sitemap.xml`.
  - Never block CSS/JS assets with `Disallow: /static/` — Google renders pages to evaluate layout and content.
- **`sitemap.xml`** served at `/sitemap.xml` (`Content-Type: application/xml; charset=utf-8`, HTTP `200`):
  - Only include canonical, indexable, HTTP `200` URLs (exclude redirects, `noindex`, API routes, query-parameter duplicates).
  - Use ISO-8601 `<lastmod>` only when genuinely updated (do not spoof today's date on every request).
  - Split sitemaps beyond 50,000 URLs or 50 MB uncompressed.
- **Canonical URLs (`<link rel="canonical">`)**:
  - Every indexable page should declare a self-referencing absolute HTTPS canonical URL (no fragments, no tracking query strings like `utm_*`).
  - Match canonical URLs identically with `sitemap.xml` entries, `og:url`, and internal links (consistent trailing slash policy, consistent `www` vs apex).
- **Status Codes & Soft-404s**:
  - Watch out for SPA catch-all routes returning HTTP `200` with `index.html` for unknown paths (`/nonexistent-page`). Return HTTP `404` for unknown pages when possible (or keep clean explicit route allowlists for marketing/tool pages), and always return `404` JSON for missing `/api/*` paths.
  - Use `301` (permanent) for moved canonical URLs and redirect HTTP → HTTPS in one hop (avoid redirect chains).
- **Robots Meta Directives**:
  - Verify production HTML has no accidental `<meta name="robots" content="noindex">` or `X-Robots-Tag: noindex`.
  - Use `max-image-preview:large, max-snippet:-1, max-video-preview:-1` on public indexable pages (`<meta name="robots" content="index, follow, max-image-preview:large">`).

## 2. SPA & Flask / Static App Rules

- **Critical content in initial HTML**: Never leave primary `<h1>`, tool explanation, feature list, or FAQ strictly JS-injected when serving a static shell. Search crawlers and AI fetchers strongly prefer immediately present semantic HTML.
- **Static MIME types**: Ensure `.js`/`.mjs` serve `application/javascript`, `.css` serves `text/css`, `.xml` serves `application/xml`, `.txt` serves `text/plain`.
- **Internationalization (`hreflang`)**: Only add `hreflang` when genuinely localized URLs exist; always pair reciprocally with `x-default`.

## 3. Security Headers vs. SEO

- `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `X-Frame-Options`, and HTTPS/HSTS improve trust without harming SEO.
- Ensure `Content-Security-Policy` does not block required fonts, thumbnails, or social-crawler fetches (`og:image` is fetched server-side by scrapers, so image URLs must be publicly accessible HTTP `200` without auth cookies).
- Add `Cache-Control: public, max-age=31536000, immutable` on hashed/versioned assets and short revalidation (`max-age=300` or `no-cache`) on HTML documents.

## 4. Core Web Vitals Targets (75th percentile field data)

| Metric | Good | Primary Fixes |
| --- | --- | --- |
| **LCP** (Largest Contentful Paint) | ≤ 2.5 s | Remove heavy blocking third-party iframes (e.g., WebGL hero embeds), inline tiny critical CSS, `fetchpriority="high"` on hero image, preconnect to font/CDN origins, compress images to WebP/AVIF. |
| **INP** (Interaction to Next Paint) | ≤ 200 ms | Defer non-critical scripts (`defer` or `type="module"`), keep event handlers lightweight, avoid heavy layout thrash during drag/scroll, throttle `pointermove`/polling updates. |
| **CLS** (Cumulative Layout Shift) | ≤ 0.1 | Set explicit `width`/`height` or CSS `aspect-ratio` on images, videos, and preview viewports (e.g., `aspect-ratio: 16 / 9`), use `font-display: swap` with metric-compatible fallbacks, reserve space for dynamic alerts/banners when above content. |

## 5. Image & Media SEO

- Serve crisp raster assets (WebP/AVIF/PNG) with explicit `width` and `height` attributes.
- Write meaningful `alt` text for informational images; use `alt=""` for purely decorative icons adjacent to visible text labels.
- Add `loading="lazy"` and `decoding="async"` on below-the-fold images and non-critical iframes.
