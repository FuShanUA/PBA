#!/usr/bin/env python3
"""Make archived docs pages self-contained and deployment-path independent.

The scraper stores upstream markup verbatim, so every image and cross-page link
is root-relative (/docs/...). That only resolves on a server rooted at the
archive; GitHub Pages serves the site under /PBA/, where those URLs escape the
project and 404. Rewriting them to archive-relative paths and absolute upstream
asset URLs makes the same files work locally and published.

Also adds the source link and section context each page was missing.
"""

import argparse
import json
import os
import re
import sys
from html import escape

from bs4 import BeautifulSoup

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.page_history import links as history_links
CONTENT_DIR = os.path.join(ROOT, "content", "docs")
DOCS_JSON = os.path.join(ROOT, "data", "sources", "docs.json")
MANIFEST = os.path.join(ROOT, "data", "docs_manifest.json")
UPSTREAM = "https://www.palantir.com"
HEADER_CLASS = "archive-page-nav"
PRODUCT_NAMES = {"foundry": "Foundry", "apollo": "Apollo", "gotham": "Gotham"}


def slug_for_path(path):
    return path.removeprefix("/docs/").strip("/").replace("/", "-")


def load_titles():
    """Section labels come from the index the site already builds.

    Listings carry a section-qualified title; t0/tt0 hold the bare heading, so
    a label never inherits another page's qualifier.
    """
    if not os.path.isfile(DOCS_JSON):
        return {}
    with open(DOCS_JSON, encoding="utf-8") as f:
        articles = json.load(f).get("articles", [])
    return {
        a["s"]: {
            "en": a.get("t0") or a.get("t") or "",
            "zh": a.get("tt0") or a.get("tt") or a.get("t0") or a.get("t") or "",
        }
        for a in articles if a.get("s")
    }


def humanize(segment):
    return " ".join(word.capitalize() for word in segment.replace("_", "-").split("-") if word)


def section_label(url, slug, lang, titles):
    """Nearest archived ancestor's title, else a readable path label.

    Upstream h1s are often just "Overview", which is meaningless in a list.
    The ancestor page carries the section name the reader needs.
    """
    path = re.sub(r"^https?://[^/]+", "", url or "")
    segments = [s for s in path.removeprefix("/docs/").strip("/").split("/") if s]
    if len(segments) < 2:
        return PRODUCT_NAMES.get(segments[0], "") if segments else ""
    for depth in range(len(segments) - 1, 0, -1):
        ancestor = "-".join(segments[:depth])
        entry = titles.get(ancestor)
        if entry and entry.get(lang):
            return entry[lang]
    parts = [PRODUCT_NAMES.get(segments[0], humanize(segments[0]))]
    # A two-segment path is itself a section landing page, so its last segment
    # names the section; deeper pages take the segments above them.
    tail = segments[1:] if len(segments) == 2 else segments[1:-1]
    parts.extend(humanize(s) for s in tail)
    return " · ".join(p for p in parts if p)


def retired_dates():
    if not os.path.isfile(MANIFEST):
        return {}
    try:
        with open(MANIFEST, encoding="utf-8") as f:
            entries = json.load(f).get("entries", {})
        return {slug: (entry.get("last_checked") or "")[:10]
                for slug, entry in entries.items() if entry.get("status") == "retired"}
    except Exception:
        return {}


def build_header(slug, lang, source_url, section, has_sibling, retired_at="", history=()):
    label = "查看 Palantir 原文" if lang == "zh" else "View original on Palantir"
    switch_label = "English" if lang == "zh" else "中文"
    sibling = "page.html" if lang == "zh" else "page_zh.html"
    pieces = []
    if retired_at:
        note = (f"此页面已于 {retired_at} 从原站下线，以下为存档副本"
                if lang == "zh" else
                f"Retired from the source site on {retired_at}; archive copy")
        pieces.append(f'<span class="archive-retired">{escape(note)}</span>')
    if section:
        pieces.append(f'<span class="archive-section">{escape(section)}</span>')
    links = []
    if has_sibling:
        links.append(f'<a href="{sibling}">{switch_label}</a>')
    for stamp_label, href in history:
        prefix = "历史 " if lang == "zh" else "Revision "
        links.append(f'<a href="{href}">{prefix}{stamp_label}</a>')
    if source_url:
        links.append(f'<a href="{escape(source_url)}" target="_blank" rel="noopener noreferrer">{label} ↗</a>')
    if links:
        pieces.append('<span class="archive-links">' + " · ".join(links) + "</span>")
    return (
        f'<div class="{HEADER_CLASS}" style="max-width:760px;margin:0 auto;'
        'padding:16px 20px 0;font-size:.82em;color:#6b6b6b;display:flex;'
        'flex-wrap:wrap;gap:4px 16px;justify-content:space-between;align-items:baseline">'
        + "".join(pieces)
        + "</div>"
    )


def normalize_html(html, slug, lang, source_url, archived, titles, retired=None):
    soup = BeautifulSoup(html, "html.parser")

    for stale in soup.select(f"div.{HEADER_CLASS}"):
        stale.decompose()

    for img in soup.find_all("img", src=True):
        if img["src"].startswith("/docs/"):
            img["src"] = UPSTREAM + img["src"]

    sibling_name = "page_zh.html" if lang == "zh" else "page.html"
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.startswith("/docs/"):
            path, _, fragment = href.partition("#")
            target = slug_for_path(path)
            if target in archived:
                rewritten = f"../{target}/{sibling_name}"
            else:
                rewritten = UPSTREAM + path
            a["href"] = rewritten + (f"#{fragment}" if fragment else "")
            continue
        # A translated page is derived from the English HTML, so it inherits
        # English sibling links. Point them at this page's own language.
        relative = re.match(r"^\.\./([^/]+)/page(?:_zh)?\.html(#.*)?$", href)
        if relative and relative.group(1) in archived:
            a["href"] = f"../{relative.group(1)}/{sibling_name}{relative.group(2) or ''}"

    section = section_label(source_url, slug, lang, titles)
    has_sibling = os.path.isfile(os.path.join(CONTENT_DIR, slug,
                                              "page.html" if lang == "zh" else "page_zh.html"))
    retired_at = (retired or {}).get(slug, "")
    history = history_links(os.path.join(CONTENT_DIR, slug), lang)
    header = BeautifulSoup(
        build_header(slug, lang, source_url, section, has_sibling, retired_at, history),
        "html.parser")
    body = soup.find("body")
    if body is None:
        return str(soup), section
    body.insert(0, header)

    # Give the browser tab and any listing the section, not a bare "Overview".
    h1 = soup.find("h1")
    heading = h1.get_text(" ", strip=True) if h1 else ""
    if soup.title and heading and section and section != heading:
        soup.title.string = f"{section} · {heading}"
    return str(soup), section


def page_url(slug):
    meta = os.path.join(CONTENT_DIR, slug, "meta.json")
    if not os.path.isfile(meta):
        return ""
    try:
        with open(meta, encoding="utf-8") as f:
            return json.load(f).get("url", "")
    except Exception:
        return ""


_CONTEXT = {}


def normalize_page(slug):
    """Normalize one page in place, for callers that just wrote it.

    The archive index and slug set are cached for the life of the process so a
    fetch run does not re-read them per page.
    """
    if not _CONTEXT:
        _CONTEXT["titles"] = load_titles()
        _CONTEXT["retired"] = retired_dates()
        _CONTEXT["archived"] = {
            s for s in os.listdir(CONTENT_DIR)
            if os.path.isfile(os.path.join(CONTENT_DIR, s, "page.html"))
        }
    _CONTEXT["archived"].add(slug)
    url = page_url(slug)
    for name, lang in (("page.html", "en"), ("page_zh.html", "zh")):
        path = os.path.join(CONTENT_DIR, slug, name)
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            original = f.read()
        updated, _ = normalize_html(original, slug, lang, url,
                                    _CONTEXT["archived"], _CONTEXT["titles"],
                                    _CONTEXT["retired"])
        if updated != original:
            with open(path, "w", encoding="utf-8") as f:
                f.write(updated)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--slug", action="append", help="limit to specific slugs")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    titles = load_titles()
    retired = retired_dates()
    slugs = args.slug or sorted(
        s for s in os.listdir(CONTENT_DIR)
        if os.path.isfile(os.path.join(CONTENT_DIR, s, "page.html"))
    )
    archived = {s for s in os.listdir(CONTENT_DIR)
                if os.path.isfile(os.path.join(CONTENT_DIR, s, "page.html"))}
    changed = 0
    for slug in slugs:
        url = page_url(slug)
        for name, lang in (("page.html", "en"), ("page_zh.html", "zh")):
            path = os.path.join(CONTENT_DIR, slug, name)
            if not os.path.isfile(path):
                continue
            with open(path, encoding="utf-8") as f:
                original = f.read()
            updated, _ = normalize_html(original, slug, lang, url, archived, titles, retired)
            if updated != original:
                changed += 1
                if not args.dry_run:
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(updated)
    print(f"{'Would rewrite' if args.dry_run else 'Rewrote'} {changed} file(s) across {len(slugs)} page(s)")


if __name__ == "__main__":
    main()
