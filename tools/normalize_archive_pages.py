#!/usr/bin/env python3
"""Give website and blog pages the same affordances the docs pages got.

Adds a source link and a language switch, repairs local image references whose
extension drifted from the downloaded file, and turns blog's root-relative
Medium links into URLs that survive being served under /PBA/ on GitHub Pages.
"""

import argparse
import json
import os
import re
import sys
from html import escape
from urllib.parse import urlparse

from bs4 import BeautifulSoup

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.page_history import links as history_links
HEADER_CLASS = "archive-page-nav"
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".avif")
# A snapshot must not run upstream code or call its form/analytics providers.
# Video and post embeds are content and stay.
TRACKER_IFRAME_HOSTS = {
    "www.google.com", "google.com",
    "www.googletagmanager.com", "googletagmanager.com",
}

SOURCES = {
    "website": {
        "dir": os.path.join(ROOT, "content", "website"),
        "names": ("page.html", "page_zh.html"),
        "upstream": "https://www.palantir.com",
    },
    "blog": {
        "dir": os.path.join(ROOT, "articles"),
        "names": ("reader.html", "reader_zh.html"),
        "upstream": "https://blog.palantir.com",
    },
}


def source_urls(source):
    if source == "website":
        path = os.path.join(ROOT, "data", "website_manifest.json")
        with open(path, encoding="utf-8") as handle:
            entries = json.load(handle).get("entries", {})
        return {slug: entry.get("url", "") for slug, entry in entries.items()}
    path = os.path.join(ROOT, "data", "sources", "blog.json")
    with open(path, encoding="utf-8") as handle:
        articles = json.load(handle).get("articles", [])
    return {a["s"]: a.get("u", "") for a in articles if a.get("s")}


def build_header(lang, source_url, sibling, section="", history=()):
    label = "查看原文" if lang == "zh" else "View original"
    switch = "English" if lang == "zh" else "中文"
    pieces = []
    if section:
        pieces.append(f'<span class="archive-section">{escape(section)}</span>')
    links = []
    if sibling:
        links.append(f'<a href="{sibling}">{switch}</a>')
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
        + "".join(pieces) + "</div>"
    )


def strip_live_embeds(soup):
    """Drop scripts and tracker/form iframes left in the captured markup."""
    removed = 0
    for frame in soup.find_all("iframe"):
        src = frame.get("src", "")
        if not src or urlparse(src).netloc in TRACKER_IFRAME_HOSTS:
            frame.decompose()
            removed += 1
    for tag in soup.find_all(["script", "noscript"]):
        tag.decompose()
        removed += 1
    return removed


def repair_images(soup, page_dir):
    """Point a reference at the file that was actually downloaded.

    The downloader picks the extension from the response, so a page can ask for
    .png while the saved file is .jpg.
    """
    fixed = 0
    for img in soup.find_all("img", src=True):
        src = img["src"].strip()
        if src != img["src"]:
            # Upstream markup occasionally carries a leading space, which makes
            # the reference look relative to any local-file check.
            img["src"] = src
            fixed += 1
        if not src or src.startswith(("http", "data:", "//")):
            continue
        target = os.path.normpath(os.path.join(page_dir, src))
        if os.path.isfile(target):
            continue
        stem = os.path.splitext(target)[0]
        for extension in IMAGE_EXTENSIONS:
            candidate = stem + extension
            if os.path.isfile(candidate):
                img["src"] = os.path.relpath(candidate, page_dir).replace(os.sep, "/")
                fixed += 1
                break
    return fixed


def rewrite_blog_links(soup, lang, archived_ids, slug_by_id, names):
    fixed = 0
    sibling = names[1] if lang == "en" else names[0]
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"]
        if not href.startswith("/") or href.startswith("//"):
            continue
        path, _, query = href.partition("?")
        tail = path.rstrip("/").split("/")[-1]
        match = re.search(r"([0-9a-f]{12})$", tail)
        if match and match.group(1) in archived_ids:
            target = slug_by_id[match.group(1)]
            anchor["href"] = f"../{target}/{sibling}"
        else:
            anchor["href"] = "https://blog.palantir.com" + href
        fixed += 1
    return fixed


def normalize(source, only=None, dry_run=False):
    config = SOURCES[source]
    base = config["dir"]
    names = config["names"]
    urls = source_urls(source)
    slug_by_id, archived_ids = {}, set()
    if source == "blog":
        for slug in urls:
            match = re.search(r"([0-9a-f]{12})$", slug)
            if match:
                slug_by_id[match.group(1)] = slug
                archived_ids.add(match.group(1))
    changed = images = links = embeds = 0
    for slug in sorted(os.listdir(base)):
        page_dir = os.path.join(base, slug)
        if not os.path.isdir(page_dir) or (only and slug not in only):
            continue
        for name in names:
            path = os.path.join(page_dir, name)
            if not os.path.isfile(path):
                continue
            lang = "zh" if name.endswith("_zh.html") else "en"
            with open(path, encoding="utf-8") as handle:
                original = handle.read()
            soup = BeautifulSoup(original, "html.parser")
            for stale in soup.select(f"div.{HEADER_CLASS}"):
                stale.decompose()
            embeds += strip_live_embeds(soup)
            images += repair_images(soup, page_dir)
            if source == "blog":
                links += rewrite_blog_links(soup, lang, archived_ids, slug_by_id, names)
            other = names[0] if lang == "zh" else names[1]
            sibling = other if os.path.isfile(os.path.join(page_dir, other)) else ""
            history = history_links(page_dir, lang, names)
            header = BeautifulSoup(
                build_header(lang, urls.get(slug, ""), sibling, history=history),
                "html.parser")
            body = soup.find("body")
            if body is None:
                continue
            body.insert(0, header)
            updated = str(soup)
            if updated != original:
                changed += 1
                if not dry_run:
                    with open(path, "w", encoding="utf-8") as handle:
                        handle.write(updated)
    print(f"{source}: {'would rewrite' if dry_run else 'rewrote'} {changed} file(s); "
          f"images repaired {images}; blog links rewritten {links}; live embeds removed {embeds}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=sorted(SOURCES), required=True)
    parser.add_argument("--slug", action="append")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    normalize(args.source, set(args.slug) if args.slug else None, args.dry_run)


if __name__ == "__main__":
    main()
