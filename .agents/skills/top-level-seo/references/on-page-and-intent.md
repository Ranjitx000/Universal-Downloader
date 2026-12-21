# On-Page SEO, Search Intent & Authority Architecture

Load this reference when optimizing titles, meta descriptions, heading structure, copy, internal links, or multi-page tool/landing-page architecture.

## 1. Search-Intent Mapping

Before writing any title or section, identify the dominant intent:
- **Transactional / Tool** ("youtube video cutter online", "trim youtube clip mp4") → Lead with the working tool immediately above the fold, followed by concise steps, supported formats/limits, and FAQ.
- **Informational** ("how to cut a youtube video without watermark") → Lead with direct answer, step-by-step instructions, comparisons, and natural CTA into the tool.
- **Commercial Comparison** ("frame-accurate vs stream copy trimming") → Comparison table with clear trade-offs and use-case recommendations.

## 2. Title Tag & Meta Description Formulas

- **`<title>` (30–60 characters, ~580px max width)**:
  - Pattern: `<Primary Keyword>: <Key Differentiator> | <Brand>`
  - Put the primary phrase in the first 30–40 characters.
  - Keep every page's title **unique** (no boilerplate duplicates).
  - Avoid ALL CAPS, pipe spam (`a | b | c | d | e`), or keyword repetition.
- **`<meta name="description">` (120–160 characters)**:
  - Summarize the concrete outcome + key proof/formats + natural call to action.
  - Unique per page; write for human click-through rate, not keyword density.

## 3. Semantic Heading Hierarchy

- Exactly **one `<h1>`** per page expressing the primary topic clearly (never hide `<h1>` with `display:none` or `sr-only` just to cram keywords; match visible layout!).
- Never skip heading levels (`h1 → h2 → h3`, not `h1 → h4`).
- Make `<h2>`s reflect real secondary user queries (e.g., *"How to Trim a YouTube Video"*, *"Supported Platforms & Formats"*, *"Frame-Accurate vs. Fast Stream Copy"*, *"Frequently Asked Questions"*).
- Do **not** use heading tags (`<h2>`/`<h3>`) for tiny UI widget labels or navbar items — use `<p>`, `<span>`, or `<label>`.

## 4. High-Converting Tool-Page Architecture (Zero Fluff)

Keep the interactive tool **above the fold**. Place SEO-rich, genuinely useful documentation **below the workbench** inside the same visual design system:

1. **Above the Fold**: Workbench / interactive tool + concise value `<h1>` + 1-line subtitle.
2. **How It Works (3–4 concise steps)**: Clear verb-led steps matching actual UI actions.
3. **Supported Platforms & Output Specs**: Clean table or card grid (formats, max resolution, trim modes, clip duration limits).
4. **Technical Differentiator Block**: Briefly explain concrete quality/reliability advantages (e.g., frame-accurate FFmpeg re-encoding vs. fast stream copy).
5. **FAQ Accordion (`<details>/<summary>`)**: 4–8 real user questions answered in 1–3 crisp sentences each (great for Featured Snippets, People Also Ask, and AI answers — zero JS needed!).
6. **Legal / Trust / Privacy Note**: Plain-language note on ephemeral file deletion, no account required, and respecting copyright / terms of service.

## 5. Multi-Page Expansion & Anti-Cannibalization

When expanding a single-page tool into a high-traffic organic site:
- Create **dedicated, genuinely tailored pages** only where search intent differs meaningfully (e.g., `/youtube-cutter`, `/youtube-to-mp3`, `/instagram-downloader`, `/facebook-video-downloader`, `/spotify-to-mp3`) — each with its own default tab/preset, unique `<title>`, unique `<h1>`, unique `<meta description>`, unique intro/FAQ, and self-referencing canonical.
- Never clone 50 near-identical thin pages swapping one synonym ("cut youtube video fast", "trim youtube video fast") — that causes keyword cannibalization and helpful-content penalties.
- Link related tool pages together using **descriptive anchor text** (e.g., `"YouTube to MP3 audio extractor"` instead of `"click here"` or `"read more"`).

## 6. E-E-A-T & Trust Signals

- Be transparent about capabilities, limits (resolution caps, clip length limits, file retention TTL), and privacy (auto-deletion).
- Avoid exaggerated claims ("100% unlimited forever", "best in the world") or fake user counts/testimonials.
- Include clear Contact / Privacy Policy / Terms / DMCA pages on public production deployments.
