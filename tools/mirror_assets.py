#!/usr/bin/env python3
"""Mirror remote images locally so the archive does not depend on the source site.

The app is meant to work without reaching palantir.com or Medium, so every image
is downloaded next to the pages that use it and referenced relatively. The
mirrored bytes are large (over a gigabyte for docs alone) and stay out of git;
the published copy keeps an onerror fallback to the original URL so GitHub Pages
still renders while the local app reads only local files.
"""

import argparse
import hashlib
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSET_DIR = "_assets"
# Consent banners and similar widgets are chrome, not content worth mirroring.
SKIP_HOSTS = {"cdn.cookielaw.org", "www.googletagmanager.com", "googletagmanager.com"}
# View counters and similar beacons are not content.
SKIP_PATH_MARKERS = ("/_/stat", "stat?event=", "/pixel", "/beacon")
EXTENSION_BY_TYPE = {
    "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif",
    "image/webp": ".webp", "image/svg+xml": ".svg", "image/avif": ".avif",
}
SOURCES = {
    "docs": ("content/docs", ("page.html", "page_zh.html")),
    "website": ("content/website", ("page.html", "page_zh.html")),
    "blog": ("articles", ("reader.html", "reader_zh.html")),
}
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
_local = threading.local()


def session():
    handle = getattr(_local, "session", None)
    if handle is None:
        handle = requests.Session()
        handle.headers.update({"User-Agent": USER_AGENT})
        _local.session = handle
    return handle


def clean_src(value):
    """Repair the URL forms the scrapers left behind."""
    src = (value or "").strip()
    if not src:
        return ""
    # Some captured markup swallowed neighbouring attributes into the value.
    src = re.split(r"\s+(?:width|height|srcset|alt)=", src)[0].strip()
    # A Wayback prefix was concatenated without a separator onto the real URL.
    match = re.match(r"^https?://web\.archive\.org(https?://.+)$", src)
    if match:
        src = match.group(1)
    if src.startswith("//"):
        src = "https:" + src
    return src


def worth_mirroring(src):
    if not src.startswith("http"):
        return False
    parsed = urlparse(src)
    if parsed.netloc in SKIP_HOSTS:
        return False
    return not any(marker in src for marker in SKIP_PATH_MARKERS)


def asset_name(url, content_type=""):
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    suffix = os.path.splitext(urlparse(url).path)[1].lower()
    if suffix not in EXTENSION_BY_TYPE.values():
        suffix = EXTENSION_BY_TYPE.get((content_type or "").split(";")[0].strip(), ".img")
    return digest + suffix


def download(url, directory):
    """Return (filename, reason). reason is None on success, 'dead' when the
    source definitively has no image, 'error' for a retryable failure."""
    target = os.path.join(directory, asset_name(url))
    if os.path.isfile(target) and os.path.getsize(target) > 0:
        return os.path.basename(target), None
    try:
        response = session().get(url, timeout=45)
        kind = (response.headers.get("Content-Type") or "").split(";")[0].strip()
        if response.status_code in (404, 410):
            return None, "dead"
        if kind and not kind.startswith("image/"):
            # A page URL captured as an image source can never render, whatever
            # status it returns.
            return None, "dead"
        if response.status_code != 200 or not response.content:
            return None, "error"
        name = asset_name(url, response.headers.get("Content-Type", ""))
        target = os.path.join(directory, name)
        with open(target, "wb") as handle:
            handle.write(response.content)
        return name, None
    except Exception:
        return None, "error"


def collect(source):
    base, names = SOURCES[source]
    base = os.path.join(ROOT, base)
    urls = set()
    for slug in os.listdir(base):
        directory = os.path.join(base, slug)
        if not os.path.isdir(directory):
            continue
        for name in names:
            path = os.path.join(directory, name)
            if not os.path.isfile(path):
                continue
            with open(path, encoding="utf-8") as handle:
                soup = BeautifulSoup(handle.read(), "html.parser")
            for img in soup.find_all("img", src=True):
                src = clean_src(img["src"])
                if worth_mirroring(src):
                    urls.add(src)
    return base, names, sorted(urls)


def mirror(source, workers=8, limit=0, dry_run=False):
    base, names, urls = collect(source)
    if limit:
        urls = urls[:limit]
    directory = os.path.join(base, ASSET_DIR)
    print(f"{source}: {len(urls)} remote image URL(s)", flush=True)
    if dry_run:
        return {"urls": len(urls), "downloaded": 0, "failed": 0, "rewritten": 0}
    os.makedirs(directory, exist_ok=True)
    mapping = {}
    failed = []
    dead = set()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for url, (name, reason) in zip(urls, pool.map(lambda u: download(u, directory), urls)):
            if name:
                mapping[url] = name
            elif reason == "dead":
                dead.add(url)
            else:
                failed.append(url)
    print(f"{source}: mirrored {len(mapping)}, dead {len(dead)}, retryable {len(failed)}", flush=True)

    rewritten = 0
    for slug in os.listdir(base):
        page_dir = os.path.join(base, slug)
        if not os.path.isdir(page_dir) or slug == ASSET_DIR:
            continue
        for name in names:
            path = os.path.join(page_dir, name)
            if not os.path.isfile(path):
                continue
            with open(path, encoding="utf-8") as handle:
                original = handle.read()
            soup = BeautifulSoup(original, "html.parser")
            touched = False
            for img in soup.find_all("img", src=True):
                src = clean_src(img["src"])
                if not src:
                    img.decompose()
                    touched = True
                    continue
                if src.startswith("http") and not worth_mirroring(src):
                    # A remote tracking beacon has no place in a snapshot. An
                    # already-local reference is not a beacon and must stay.
                    img.decompose()
                    touched = True
                    continue
                if src in dead:
                    img.decompose()
                    touched = True
                    continue
                # Repair a reference written relative to the wrong directory.
                if src.startswith(f"{ASSET_DIR}/"):
                    candidate = f"../{src}"
                    if os.path.isfile(os.path.join(page_dir, candidate)):
                        img["src"] = candidate
                        touched = True
                    continue
                if src != img["src"]:
                    img["src"] = src
                    touched = True
                if img["src"].startswith(f"../{ASSET_DIR}/"):
                    # Responsive candidates still point upstream and the browser
                    # prefers them over src, which would defeat the mirror. The
                    # local copy is the archived resolution.
                    for attribute in ("srcset", "sizes"):
                        if img.has_attr(attribute):
                            del img[attribute]
                            touched = True
                local = mapping.get(src)
                if not local:
                    continue
                # Assets live beside the page directories, not inside them.
                relative = f"../{ASSET_DIR}/{local}"
                if img["src"] != relative:
                    img["src"] = relative
                    # Published copies have no mirrored bytes; fall back there.
                    img["onerror"] = f"this.onerror=null;this.src='{src}'"
                    touched = True
            if touched:
                rewritten += 1
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(str(soup))
    print(f"{source}: rewrote {rewritten} file(s)", flush=True)
    if failed:
        with open(os.path.join(ROOT, "data", f"mirror_failed_{source}.json"), "w",
                  encoding="utf-8") as handle:
            import json
            json.dump(failed, handle, ensure_ascii=False, indent=2)
    return {"urls": len(urls), "downloaded": len(mapping),
            "failed": len(failed), "rewritten": rewritten}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=sorted(SOURCES), required=True)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    mirror(args.source, args.workers, args.limit, args.dry_run)


if __name__ == "__main__":
    main()
