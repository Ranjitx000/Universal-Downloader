# GEO / AEO (AI Search & Answer-Engine Optimization)

Load this reference when optimizing visibility for Google AI Overviews, ChatGPT Search, Perplexity, Claude, and Bing Copilot.

## 1. Answer-First Content Formatting

AI retrieval pipelines extract concise, self-contained passages:
- Put a **1–2 sentence direct answer** immediately under each question `<h2>` or `<summary>` before elaborating.
- Define entities explicitly with **consistent naming** (brand name, exact tool category, exact supported inputs/outputs, exact limits).
- Use **structured comparisons** (Markdown/HTML `<table>` for formats, resolutions, codec specs, trim engines) — tables parse far more reliably than buried prose paragraphs.
- Keep paragraphs short (2–4 lines) with concrete verifiable facts instead of vague marketing adjectives.

## 2. `llms.txt` Convention

Serve a clean, concise `/llms.txt` (`Content-Type: text/plain; charset=utf-8`) at the site root summarizing the site for LLM agents:

```markdown
# Brand Name

> One-sentence factual description of what the application does and who it is for.

## Key Capabilities
- YouTube video trimming (frame-accurate or fast stream copy)
- Output formats: MP4 (1080p/720p/480p/360p), MP3 (192 kbps), M4A (192 kbps)
- Also supports public Instagram, Facebook, and Spotify metadata-matched audio

## Primary Pages
- [YouTube Video Cutter](https://YOUR_DOMAIN/): Interactive preview player and clip downloader.
- [API Health](https://YOUR_DOMAIN/api/health): Runtime capabilities and clip limits.

## Limits & Privacy
- Clips are limited to configured max duration and auto-deleted after retention TTL.
- Users are responsible for downloading only media they have rights to use.
```

Keep it truthful, concise (< 8 KB), and consistent with visible site copy.

## 3. AI Crawler Policy in `robots.txt`

Explicitly decide whether to allow search/retrieval bots (do **not** accidentally block them with blanket rules):
- Retrieval/citation bots commonly allowed for public visibility: `OAI-SearchBot`, `ChatGPT-User`, `PerplexityBot`, `Claude-Web`, `Applebot`, `Googlebot`, `Bingbot`.
- If the site owner wants search citations while opting out of model training, document the distinction (e.g., allowing `OAI-SearchBot` while choosing policy on `GPTBot` / `Google-Extended`). Never silently block crawlers without asking the owner.

## 4. Citation-Readiness Checklist

- [ ] Primary HTML contains full core description, features, specs table, and FAQ without requiring JS execution.
- [ ] Consistent brand entity across `<title>`, `<h1>`, `og:site_name`, JSON-LD `Organization`/`WebSite`, and `llms.txt`.
- [ ] Exact concrete facts (formats, resolutions, encoding mode, clip limits, retention window) appear in plain text.
- [ ] Zero hype claims, zero hidden keyword dumps, zero contradicted specs between UI and schema.
