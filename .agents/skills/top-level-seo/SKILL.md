---
name: top-level-seo
description: >-
  End-to-end technical, on-page, structured-data, Core Web Vitals, and AI-search
  (GEO/AEO) SEO optimization and auditing workflow. Use when the user asks to
  improve SEO, boost organic rankings, run an SEO audit, add or fix meta tags,
  canonical URLs, Open Graph/Twitter cards, JSON-LD schema, robots.txt,
  sitemap.xml, llms.txt, heading hierarchy, internal linking, or search crawlability
  and indexation. Do not use for paid ads/PPC, black-hat link schemes, or pure
  backend refactoring unrelated to search visibility.
---

# Top-Level SEO

Use this workflow to take a web app, landing page, documentation site, or content library from baseline to top-tier organic search and AI-search readiness with measurable, code-verified improvements.

## Core Principles

- **Evidence before edits**: Run the bundled audit script on the actual HTML/site files before changing anything.
- **No black-hat tactics**: Never suggest keyword stuffing, cloaking, doorway pages, hidden text, fake reviews/ratings schema, or manipulative link schemes.
- **White-hat compounding signals**: Prioritize crawlability, clean semantics, truthful structured data matching visible content, real performance (LCP/INP/CLS), and direct answers to user search intent.
- **Preserve app security & CSP**: When adding JSON-LD, analytics, or external fonts, verify compatibility with existing `Content-Security-Policy` headers (note: inline `<script type="application/ld+json">` is data, not executable JS in modern browsers, though strict CSP policies should be checked).
- **Truthful placeholders**: Never invent fake domain URLs, fake aggregate ratings, fake author bios, or fake business addresses. Use an explicit env/config variable or clearly flagged placeholder when production domain is unknown.

## Workflow

### Step 1: Audit Baseline with `seo_audit.py`

Run the zero-dependency audit script against the site's static output folder or HTML file:

```powershell
# Windows / PowerShell
python .agents/skills/top-level-seo/scripts/seo_audit.py --dir public

# macOS / Linux
python3 .agents/skills/top-level-seo/scripts/seo_audit.py --dir public
```

Optional flags:
- `--base-url https://example.com` — verify canonical and `og:url` host alignment.
- `--json` — emit machine-readable findings for CI checks.
- `--fail-below 85` — exit with status `1` if the weighted score is below threshold.

Also inspect the app router/entrypoint (e.g., Flask `app.py`, Next.js `app/`, Vite config) to verify whether `robots.txt`, `sitemap.xml`, `llms.txt`, clean URLs, and 404 status codes are properly served (never return HTTP `200` SPA fallback HTML for missing API/asset/crawler URLs without care).

### Step 2: Load Only the Relevant Reference Guide(s)

Read only what applies to the audit findings:

| Area | Reference |
| --- | --- |
| Crawlability, indexation, canonicals, SPA/SSR traps, HTTP headers, `robots.txt`, `sitemap.xml`, Core Web Vitals | [technical-and-cwv.md](./references/technical-and-cwv.md) |
| JSON-LD structured data (`WebApplication`, `FAQPage`, `HowTo`, `BreadcrumbList`, `Article`, `Organization`), Open Graph, Twitter/X Cards | [structured-data-and-serp.md](./references/structured-data-and-serp.md) |
| Search intent, title/meta formulas, heading hierarchy, internal linking, E-E-A-T, tool/programmatic pages, cannibalization | [on-page-and-intent.md](./references/on-page-and-intent.md) |
| AI Overviews, ChatGPT, Perplexity, Claude citations, `llms.txt`, answer-first formatting, crawler policy | [geo-aeo-ai-search.md](./references/geo-aeo-ai-search.md) |
| Production-ready happy-path, hardened Flask/HTML variants, and anti-pattern → corrected examples | [anti-patterns-and-examples.md](./references/anti-patterns-and-examples.md) |

### Step 3: Prioritize Fixes by Impact × Effort

Fix issues in strict priority order:

1. **P0 — Indexation & Crawl Blockers**: Accidental `noindex`, broken/missing `robots.txt`, soft-404s, non-HTML render-blocked primary content, missing `<title>`/`lang`/viewport, wrong canonical pointing to another page or localhost, broken local assets.
2. **P1 — SERP CTR & Rich Results**: Keyword-first unique `<title>` (30–60 chars), compelling benefit-driven `<meta name="description">` (120–160 chars), complete Open Graph + Twitter/X Card tags with a real `1200×630` social image, valid JSON-LD matching visible page content, `sitemap.xml` with canonical URLs.
3. **P2 — On-Page Authority & Content Depth**: Single semantic `<h1>`, logical `h1 → h2 → h3` outline, intent-aligned sections (how-to steps, supported formats/features, concise FAQ matching real queries), descriptive internal link anchors, image `alt` + `width`/`height`.
4. **P3 — Core Web Vitals & AI Search (GEO/AEO)**: Defer non-critical scripts, `font-display: swap` + `preconnect`, lazy-load below-the-fold media/iframes, answer-first summary blocks, factual entity naming, and optional `llms.txt`.

### Step 4: Implement Clean, Minimal Changes

- Keep UI aesthetics intact — integrate SEO copy cleanly into the existing design system rather than dumping walls of footer keyword text.
- Only add `FAQPage`, `HowTo`, `SoftwareApplication`/`WebApplication`, or `BreadcrumbList` schema for content that is **visibly rendered** on the page.
- Never fabricate `aggregateRating`, `review`, `price`, or fake traffic stats in structured data.
- For server-rendered or Flask apps, serve `/robots.txt`, `/sitemap.xml`, and `/llms.txt` cleanly with proper `Content-Type` headers (`text/plain`, `application/xml`, `text/plain`) and absolute production URLs driven by a `PUBLIC_BASE_URL` env var.

### Step 5: Verify & Report

1. Re-run `seo_audit.py --dir <static_dir>` and confirm:
   - Score improved (target **≥ 90/100** with **0 critical errors**).
   - Every JSON-LD block parses cleanly with valid `@context` and `@type`.
   - Zero duplicate titles/descriptions across audited pages.
   - Zero broken local asset references.
2. Run the project's existing test suite (e.g., `pytest -v`, `npm test`, `npm run build`) to ensure SEO edits caused zero regressions.
3. Return a crisp report containing:
   - **Score Delta** (before → after, critical/warning counts)
   - **Changes Made** (grouped by P0–P3 with file links)
   - **Verification Results** (audit output + test results)
   - **Manual Post-Deploy Checklist** (Google Search Console submission, Bing Webmaster Tools, Rich Results Test, social card debugger, Lighthouse/CrUX check, setting `PUBLIC_BASE_URL`, uploading a `1200×630` OG image if missing).

## Limitations

- Automated static audits cannot replace live Google Search Console crawl data, real-user CrUX Core Web Vitals, backlink authority analysis, or SERP competitor content reviews.
- On JavaScript-only SPAs, HTML-only audits inspect the initial shell; pair with a rendered headless check or SSR/pre-rendering when indexing dynamic routes.
- Structured data eligibility follows current search-engine policies (e.g., Google restricts `FAQPage` rich results to authoritative sites while still reading schema for understanding).
