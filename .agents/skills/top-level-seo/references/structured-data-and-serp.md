# Structured Data (JSON-LD) & Social SERP Metadata

Load this reference when adding or validating JSON-LD schema, Open Graph tags, Twitter/X Cards, or rich-result metadata.

## 1. Strict Rules

- Use **`<script type="application/ld+json">`** (Google's preferred format).
- Every block must parse as strict JSON (no trailing commas, no comments) and include `"@context": "https://schema.org"`.
- **Match visible content**: Do not mark up FAQs, steps, ratings, prices, or features that aren't visibly shown on the page.
- **No fabricated ratings**: Never invent `aggregateRating`, `review`, `ratingCount`, or `offers` values unless backed by real verified user data.
- **Combine entities cleanly with `@graph`** inside one JSON-LD script when describing a page with multiple connected entities.
- Note: Search engines evolve rich-result eligibility (e.g., Google limits `FAQPage` rich snippets mainly to authoritative/government/health sites, yet valid `FAQPage` schema still improves entity/topic comprehension and AI search extraction).

## 2. Recommended Schemas by Page Type

| Page Type | Primary Schema(s) |
| --- | --- |
| Online tool / web app (e.g., video cutter, converter) | `WebApplication` + `WebSite` + `Organization` (+ `HowTo` / `FAQPage` if visibly shown) |
| SaaS / marketing landing page | `SoftwareApplication` / `WebSite` + `Organization` + `FAQPage` |
| Docs / tutorial / guide | `TechArticle` / `Article` + `BreadcrumbList` + `HowTo` |
| Blog post | `BlogPosting` (`headline`, `datePublished`, `dateModified`, `author`, `image`) + `BreadcrumbList` |
| Multi-page tool cluster | `CollectionPage` + `BreadcrumbList` + per-tool `WebApplication` |

## 3. Ready-to-Adapt `@graph` Template for a Web Tool

Replace `https://YOUR_DOMAIN` with the real production domain (never ship `localhost` or invented fake domains in production):

```html
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@graph": [
    {
      "@type": "WebSite",
      "name": "Example Tool Name",
      "url": "https://YOUR_DOMAIN/"
    },
    {
      "@type": "WebApplication",
      "name": "Example Tool Name",
      "url": "https://YOUR_DOMAIN/",
      "applicationCategory": "MultimediaApplication",
      "operatingSystem": "Any (Web Browser)",
      "description": "Concise factual description matching the page meta description.",
      "featureList": [
        "Feature one visibly supported on the page",
        "Feature two visibly supported on the page"
      ],
      "offers": {
        "@type": "Offer",
        "price": "0",
        "priceCurrency": "USD"
      }
    },
    {
      "@type": "FAQPage",
      "mainEntity": [
        {
          "@type": "Question",
          "name": "Exact visible question text?",
          "acceptedAnswer": {
            "@type": "Answer",
            "text": "Exact concise visible answer text."
          }
        }
      ]
    }
  ]
}
</script>
```

Only include `"offers"` when the pricing (`"0"` for genuinely free) is accurate and clear to users.

## 4. Open Graph & Twitter/X Card Tags

Include on every indexable page:

```html
<meta property="og:type" content="website">
<meta property="og:site_name" content="Brand Name">
<meta property="og:title" content="Primary Benefit + Brand (50-60 chars)">
<meta property="og:description" content="Actionable summary matching search intent (120-160 chars).">
<meta property="og:url" content="https://YOUR_DOMAIN/">
<meta property="og:image" content="https://YOUR_DOMAIN/og-image.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="Descriptive preview image caption">
<meta property="og:locale" content="en_US">

<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="Primary Benefit + Brand">
<meta name="twitter:description" content="Actionable summary matching search intent.">
<meta name="twitter:image" content="https://YOUR_DOMAIN/og-image.png">
<meta name="twitter:image:alt" content="Descriptive preview image caption">
```

- Social preview image requirements: `1200×630` PNG/JPG/WebP, < 5 MB, absolute HTTPS URL, readable text contrast inside the central safe zone, no auth wall.

## 5. Favicons & App Manifest

Provide `<link rel="icon">` (SVG or PNG sizes `32×32`, `192×192`), `<link rel="apple-touch-icon">`, `<meta name="theme-color">`, and optionally `site.webmanifest` so mobile SERPs and browser bookmarks render crisp brand icons (never return bare empty `204` permanently once a real favicon exists).
