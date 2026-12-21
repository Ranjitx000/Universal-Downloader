#!/usr/bin/env python3
"""Zero-dependency technical, on-page, structured-data, and GEO/AEO SEO auditor.

Audits a single HTML file or a static site directory (e.g., `public/`, `dist/`)
and outputs a prioritized report with a weighted 0-100 score.
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

GENERIC_ANCHORS = frozenset({
    "click here",
    "here",
    "read more",
    "learn more",
    "more",
    "link",
    "this",
})

SCHEMA_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "WebApplication": ("name", "url"),
    "SoftwareApplication": ("name", "applicationCategory"),
    "Organization": ("name", "url"),
    "WebSite": ("name", "url"),
    "Article": ("headline",),
    "BlogPosting": ("headline",),
    "TechArticle": ("headline",),
    "FAQPage": ("mainEntity",),
    "BreadcrumbList": ("itemListElement",),
    "HowTo": ("name", "step"),
}


@dataclass
class Finding:
    severity: str  # "critical", "warning", "info"
    category: str
    page: str
    message: str


class _SEOHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.html_lang: str | None = None
        self.has_charset = False
        self.viewport: str | None = None
        self.title_parts: list[str] = []
        self._in_title = False
        self.meta_by_name: dict[str, list[str]] = {}
        self.meta_by_prop: dict[str, list[str]] = {}
        self.canonicals: list[str] = []
        self.has_favicon = False
        self.headings: list[tuple[int, str]] = []
        self._heading_level: int | None = None
        self._heading_buf: list[str] = []
        self.images: list[dict[str, str | None]] = []
        self.links: list[dict[str, str | None]] = []
        self._link_href: str | None = None
        self._link_buf: list[str] = []
        self.scripts_head_blocking: list[str] = []
        self._in_head = False
        self._in_jsonld = False
        self._jsonld_buf: list[str] = []
        self.jsonld_blocks: list[str] = []
        self.local_refs: list[tuple[str, str]] = []
        self.has_main_landmark = False
        self.iframes: list[dict[str, str | None]] = []
        self.preconnects = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr = {k.lower(): v for k, v in attrs}

        if t == "html":
            self.html_lang = attr.get("lang")
        elif t == "head":
            self._in_head = True
        elif t == "main":
            self.has_main_landmark = True
        elif t == "title":
            self._in_title = True
        elif t == "meta":
            if attr.get("charset"):
                self.has_charset = True
            http_equiv = (attr.get("http-equiv") or "").lower()
            content = (attr.get("content") or "").strip()
            if http_equiv == "content-type" and "charset=" in content.lower():
                self.has_charset = True
            name = (attr.get("name") or "").lower()
            prop = (attr.get("property") or "").lower()
            if name:
                self.meta_by_name.setdefault(name, []).append(content)
                if name == "viewport":
                    self.viewport = content
            if prop:
                self.meta_by_prop.setdefault(prop, []).append(content)
        elif t == "link":
            rel = (attr.get("rel") or "").lower()
            href = (attr.get("href") or "").strip()
            rel_tokens = set(rel.split())
            if "canonical" in rel_tokens and href:
                self.canonicals.append(href)
            if "icon" in rel_tokens or "shortcut" in rel_tokens and "icon" in rel_tokens:
                self.has_favicon = True
            if "preconnect" in rel_tokens:
                self.preconnects += 1
            if "stylesheet" in rel_tokens and href:
                self.local_refs.append(("stylesheet", href))
        elif t in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._heading_level = int(t[1])
            self._heading_buf = []
        elif t == "img":
            self.images.append({
                "src": attr.get("src"),
                "alt": attr.get("alt"),
                "width": attr.get("width"),
                "height": attr.get("height"),
                "loading": attr.get("loading"),
            })
            if attr.get("src"):
                self.local_refs.append(("img", attr["src"] or ""))
        elif t == "a":
            self._link_href = attr.get("href")
            self._link_buf = []
            if self._link_href:
                self.local_refs.append(("link", self._link_href))
        elif t == "script":
            stype = (attr.get("type") or "").lower().strip()
            src = (attr.get("src") or "").strip()
            if stype == "application/ld+json":
                self._in_jsonld = True
                self._jsonld_buf = []
            elif src:
                self.local_refs.append(("script", src))
                if (
                    self._in_head
                    and "defer" not in attr
                    and "async" not in attr
                    and stype != "module"
                ):
                    self.scripts_head_blocking.append(src)
        elif t == "iframe":
            self.iframes.append({
                "src": attr.get("src"),
                "loading": attr.get("loading"),
                "title": attr.get("title"),
            })

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "head":
            self._in_head = False
        elif t == "title":
            self._in_title = False
        elif t in {"h1", "h2", "h3", "h4", "h5", "h6"} and self._heading_level is not None:
            text = " ".join("".join(self._heading_buf).split())
            self.headings.append((self._heading_level, text))
            self._heading_level = None
            self._heading_buf = []
        elif t == "a" and self._link_href is not None:
            text = " ".join("".join(self._link_buf).split())
            self.links.append({"href": self._link_href, "text": text})
            self._link_href = None
            self._link_buf = []
        elif t == "script" and self._in_jsonld:
            self.jsonld_blocks.append("".join(self._jsonld_buf))
            self._in_jsonld = False
            self._jsonld_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        if self._heading_level is not None:
            self._heading_buf.append(data)
        if self._link_href is not None:
            self._link_buf.append(data)
        if self._in_jsonld:
            self._jsonld_buf.append(data)

    @property
    def title(self) -> str:
        return " ".join("".join(self.title_parts).split())


def _is_external_or_special(ref: str) -> bool:
    stripped = ref.strip()
    if not stripped or stripped.startswith(("#", "data:", "mailto:", "tel:", "javascript:", "//")):
        return True
    parsed = urlsplit(stripped)
    return bool(parsed.scheme or parsed.netloc)


def _validate_jsonld_node(node: dict[str, Any], page: str, findings: list[Finding]) -> None:
    raw_type = node.get("@type")
    types = raw_type if isinstance(raw_type, list) else ([raw_type] if raw_type else [])
    if not types:
        findings.append(Finding("warning", "schema", page, "JSON-LD entity missing '@type'."))
        return
    for schema_type in types:
        if not isinstance(schema_type, str):
            continue
        req = SCHEMA_REQUIRED_FIELDS.get(schema_type, ())
        for field in req:
            if not node.get(field):
                findings.append(
                    Finding(
                        "warning",
                        "schema",
                        page,
                        f"JSON-LD '{schema_type}' missing recommended field '{field}'.",
                    )
                )
        if schema_type == "FAQPage":
            entities = node.get("mainEntity")
            if not isinstance(entities, list) or not entities:
                findings.append(
                    Finding("warning", "schema", page, "FAQPage 'mainEntity' must be a non-empty array.")
                )


def _audit_html_file(
    html_path: Path,
    root_dir: Path,
    *,
    base_url: str | None = None,
) -> tuple[str, _SEOHTMLParser, list[Finding]]:
    rel = html_path.relative_to(root_dir).as_posix()
    findings: list[Finding] = []
    content = html_path.read_text(encoding="utf-8", errors="replace")

    parser = _SEOHTMLParser()
    parser.feed(content)

    # Basics
    if not parser.html_lang:
        findings.append(Finding("warning", "technical", rel, "Missing 'lang' attribute on <html>."))
    if not parser.has_charset:
        findings.append(Finding("critical", "technical", rel, "Missing <meta charset='UTF-8'>."))
    if not parser.viewport:
        findings.append(Finding("critical", "technical", rel, "Missing <meta name='viewport'>."))
    if not parser.has_main_landmark:
        findings.append(Finding("info", "semantics", rel, "No <main> landmark element found."))
    if not parser.has_favicon:
        findings.append(Finding("warning", "serp", rel, "Missing <link rel='icon'> favicon declaration."))

    # Robots meta
    robots_vals = [v.lower() for v in parser.meta_by_name.get("robots", [])]
    if any("noindex" in v for v in robots_vals):
        findings.append(Finding("critical", "indexation", rel, "Page sets meta robots 'noindex'."))

    # Title
    title = parser.title
    if not title:
        findings.append(Finding("critical", "on-page", rel, "Missing <title> tag."))
    elif len(title) < 30:
        findings.append(
            Finding("warning", "on-page", rel, f"Title is short ({len(title)} chars; target 30-60).")
        )
    elif len(title) > 65:
        findings.append(
            Finding("warning", "on-page", rel, f"Title may truncate ({len(title)} chars; target 30-60).")
        )

    # Meta description
    descs = parser.meta_by_name.get("description", [])
    if not descs or not descs[0]:
        findings.append(Finding("critical", "on-page", rel, "Missing <meta name='description'>."))
    else:
        dlen = len(descs[0])
        if dlen < 110:
            findings.append(
                Finding("warning", "on-page", rel, f"Meta description is short ({dlen} chars; target 120-160).")
            )
        elif dlen > 165:
            findings.append(
                Finding("warning", "on-page", rel, f"Meta description may truncate ({dlen} chars; target 120-160).")
            )

    # Canonical
    if not parser.canonicals:
        findings.append(Finding("warning", "technical", rel, "Missing <link rel='canonical'>."))
    elif len(parser.canonicals) > 1:
        findings.append(Finding("critical", "technical", rel, "Multiple canonical tags detected."))
    else:
        canon = parser.canonicals[0]
        parsed_canon = urlsplit(canon)
        if parsed_canon.scheme not in {"https", "http"} or not parsed_canon.netloc:
            findings.append(Finding("warning", "technical", rel, f"Canonical URL should be absolute: '{canon}'."))
        elif "localhost" in parsed_canon.netloc or "127.0.0.1" in parsed_canon.netloc:
            findings.append(Finding("critical", "technical", rel, f"Canonical points to localhost: '{canon}'."))
        elif base_url:
            expected_host = urlsplit(base_url).netloc.lower()
            if expected_host and parsed_canon.netloc.lower() != expected_host:
                findings.append(
                    Finding(
                        "warning",
                        "technical",
                        rel,
                        f"Canonical host '{parsed_canon.netloc}' differs from --base-url '{expected_host}'.",
                    )
                )

    # Open Graph & Twitter Card
    for og_tag in ("og:title", "og:description", "og:type", "og:url", "og:image"):
        if not parser.meta_by_prop.get(og_tag):
            findings.append(Finding("warning", "social", rel, f"Missing Open Graph tag '{og_tag}'."))

    for tw_tag in ("twitter:card", "twitter:title", "twitter:description", "twitter:image"):
        if not parser.meta_by_name.get(tw_tag):
            findings.append(Finding("warning", "social", rel, f"Missing Twitter/X tag '{tw_tag}'."))

    # Headings
    h1s = [text for level, text in parser.headings if level == 1]
    if not h1s:
        findings.append(Finding("critical", "on-page", rel, "Missing <h1> heading."))
    elif len(h1s) > 1:
        findings.append(Finding("warning", "on-page", rel, f"Found {len(h1s)} <h1> headings (prefer 1)."))

    prev_level = 0
    for level, text in parser.headings:
        if prev_level and level > prev_level + 1:
            findings.append(
                Finding(
                    "warning",
                    "semantics",
                    rel,
                    f"Heading level skipped: h{prev_level} -> h{level} ('{text[:40]}').",
                )
            )
            break
        prev_level = level

    # Images
    missing_alt = sum(1 for img in parser.images if img["alt"] is None)
    missing_dims = sum(
        1
        for img in parser.images
        if img["src"] and (not img["width"] or not img["height"])
    )
    if missing_alt:
        findings.append(Finding("warning", "accessibility", rel, f"{missing_alt} <img> tag(s) missing 'alt' attribute."))
    if missing_dims:
        findings.append(
            Finding("info", "cwv", rel, f"{missing_dims} <img> tag(s) missing explicit width/height (CLS risk).")
        )

    # Generic anchors
    generic_links = [
        ln["text"] for ln in parser.links if (ln["text"] or "").strip().lower() in GENERIC_ANCHORS
    ]
    if generic_links:
        findings.append(
            Finding("info", "on-page", rel, f"{len(generic_links)} link(s) use generic anchor text (e.g., '{generic_links[0]}').")
        )

    # Blocking scripts in head & iframes
    if parser.scripts_head_blocking:
        findings.append(
            Finding(
                "warning",
                "cwv",
                rel,
                f"{len(parser.scripts_head_blocking)} render-blocking <script> tag(s) in <head>.",
            )
        )
    for iframe in parser.iframes:
        if not iframe.get("title"):
            findings.append(Finding("info", "accessibility", rel, "<iframe> missing descriptive 'title' attribute."))
        if (iframe.get("loading") or "").lower() != "lazy":
            findings.append(Finding("info", "cwv", rel, "<iframe> missing loading='lazy'."))

    # JSON-LD structured data
    if not parser.jsonld_blocks:
        findings.append(Finding("warning", "schema", rel, "No JSON-LD <script type='application/ld+json'> found."))
    else:
        for idx, raw_block in enumerate(parser.jsonld_blocks, start=1):
            try:
                parsed_json = json.loads(raw_block.strip())
            except json.JSONDecodeError as exc:
                findings.append(
                    Finding("critical", "schema", rel, f"JSON-LD block #{idx} is invalid JSON: {exc.msg}.")
                )
                continue
            if not isinstance(parsed_json, dict) or "schema.org" not in str(parsed_json.get("@context", "")):
                findings.append(
                    Finding("warning", "schema", rel, f"JSON-LD block #{idx} missing '@context': 'https://schema.org'.")
                )
                continue
            graph = parsed_json.get("@graph")
            if isinstance(graph, list):
                for node in graph:
                    if isinstance(node, dict):
                        _validate_jsonld_node(node, rel, findings)
            else:
                _validate_jsonld_node(parsed_json, rel, findings)

    # Broken local assets (relative paths only)
    for kind, ref in parser.local_refs:
        if kind == "link" and not ref.endswith((".html", ".htm", ".xml", ".txt", ".pdf")):
            continue
        if _is_external_or_special(ref):
            continue
        clean_ref = urlsplit(ref).path.lstrip("/")
        if not clean_ref:
            continue
        candidate = (html_path.parent / clean_ref) if not ref.startswith("/") else (root_dir / clean_ref)
        if not candidate.exists():
            findings.append(Finding("critical", "technical", rel, f"Broken local {kind} reference: '{ref}'."))

    return rel, parser, findings


def _audit_site_files(root_dir: Path, findings: list[Finding]) -> None:
    robots_path = root_dir / "robots.txt"
    if not robots_path.is_file():
        findings.append(Finding("warning", "crawlability", "(site)", "Missing robots.txt in site root."))
    else:
        text = robots_path.read_text(encoding="utf-8", errors="replace")
        if "sitemap:" not in text.lower():
            findings.append(Finding("info", "crawlability", "robots.txt", "robots.txt does not declare a Sitemap: line."))

    sitemap_path = root_dir / "sitemap.xml"
    if not sitemap_path.is_file():
        findings.append(Finding("warning", "crawlability", "(site)", "Missing sitemap.xml in site root."))
    else:
        try:
            ET.fromstring(sitemap_path.read_text(encoding="utf-8", errors="replace"))
        except ET.ParseError as exc:
            findings.append(Finding("critical", "crawlability", "sitemap.xml", f"Invalid XML in sitemap.xml: {exc}."))

    llms_path = root_dir / "llms.txt"
    if not llms_path.is_file():
        findings.append(Finding("info", "geo-aeo", "(site)", "No llms.txt found (optional AI-search discovery file)."))


def _compute_score(findings: list[Finding]) -> int:
    penalties = {"critical": 12, "warning": 4, "info": 1}
    total_penalty = sum(penalties.get(f.severity, 0) for f in findings)
    return max(0, 100 - total_penalty)


def _format_markdown(score: int, page_count: int, findings: list[Finding]) -> str:
    counts = {"critical": 0, "warning": 0, "info": 0}
    for f in findings:
        counts[f.severity] = counts.get(f.severity, 0) + 1

    lines = [
        f"SEO Score: {score}/100 ({page_count} page(s) audited)",
        f"Summary: {counts['critical']} critical, {counts['warning']} warning, {counts['info']} info",
        "",
    ]
    if not findings:
        lines.append("No issues found.")
        return "\n".join(lines)

    order = {"critical": 0, "warning": 1, "info": 2}
    lines.append("| Severity | Category | Page | Finding |")
    lines.append("| --- | --- | --- | --- |")
    for f in sorted(findings, key=lambda x: (order[x.severity], x.page, x.category)):
        lines.append(f"| {f.severity.upper()} | {f.category} | {f.page} | {f.message} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit HTML/static sites for SEO & GEO/AEO readiness.")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--dir", type=Path, help="Site static root directory (e.g., public or dist).")
    target.add_argument("--file", type=Path, help="Single HTML file to audit.")
    parser.add_argument("--base-url", help="Expected canonical production origin (e.g., https://example.com).")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    parser.add_argument("--fail-below", type=int, default=None, help="Exit 1 if score is below threshold.")
    args = parser.parse_args(argv)

    if args.file:
        html_files = [args.file.resolve()]
        if not html_files[0].is_file():
            print(f"Error: file not found: {args.file}", file=sys.stderr)
            return 2
        root_dir = html_files[0].parent
    else:
        root_dir = args.dir.resolve()
        if not root_dir.is_dir():
            print(f"Error: directory not found: {args.dir}", file=sys.stderr)
            return 2
        html_files = sorted(root_dir.rglob("*.html"))
        if not html_files:
            print(f"Error: no .html files found under {root_dir}", file=sys.stderr)
            return 2

    findings: list[Finding] = []
    seen_titles: dict[str, str] = {}
    seen_descs: dict[str, str] = {}

    for html_file in html_files:
        rel, parsed, page_findings = _audit_html_file(html_file, root_dir, base_url=args.base_url)
        findings.extend(page_findings)

        if parsed.title:
            norm_title = parsed.title.lower()
            if norm_title in seen_titles:
                findings.append(
                    Finding("warning", "on-page", rel, f"Duplicate <title> matching '{seen_titles[norm_title]}'.")
                )
            else:
                seen_titles[norm_title] = rel

        desc_vals = parsed.meta_by_name.get("description", [])
        if desc_vals and desc_vals[0]:
            norm_desc = desc_vals[0].lower()
            if norm_desc in seen_descs:
                findings.append(
                    Finding("warning", "on-page", rel, f"Duplicate meta description matching '{seen_descs[norm_desc]}'.")
                )
            else:
                seen_descs[norm_desc] = rel

    _audit_site_files(root_dir, findings)
    score = _compute_score(findings)

    if args.json:
        print(
            json.dumps(
                {
                    "score": score,
                    "pages_audited": len(html_files),
                    "findings": [asdict(f) for f in findings],
                },
                indent=2,
            )
        )
    else:
        print(_format_markdown(score, len(html_files), findings))

    if args.fail_below is not None and score < args.fail_below:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
