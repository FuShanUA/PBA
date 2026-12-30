#!/usr/bin/env python3
"""Record which localized pages have no English counterpart upstream.

A page offered in several languages is archived through its English version.
A page that exists only in German or French has nothing to stand in for it, so
it belongs in the archive. This probes the English path of every localized URL
the archive knows about and writes the exceptions the taxonomy consults.
"""

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from scrapers.website_taxonomy import NON_ENGLISH_LOCALES, normalized_path

OUTPUT = os.path.join(ROOT, "data", "website_locale_only.json")
MANIFEST = os.path.join(ROOT, "data", "website_manifest.json")
SITEMAP = "https://www.palantir.com/sitemap.xml"


def localized_paths():
    paths = set()
    with open(MANIFEST, encoding="utf-8") as handle:
        for entry in json.load(handle).get("entries", {}).values():
            if entry.get("url"):
                paths.add(normalized_path(urlparse(entry["url"]).path))
    try:
        response = requests.get(SITEMAP, timeout=60,
                                headers={"User-Agent": "Mozilla/5.0"})
        for loc in re.findall(r"<loc>([^<]+)</loc>", response.text):
            if "palantir.com" in loc:
                paths.add(normalized_path(urlparse(loc).path))
    except Exception as exc:
        print(f"sitemap fetch failed: {str(exc)[:80]}")
    return sorted(p for p in paths
                  if [s for s in p.strip("/").split("/") if s]
                  and [s for s in p.strip("/").split("/") if s][-1].lower() in NON_ENGLISH_LOCALES)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    paths = localized_paths()
    print(f"localized paths: {len(paths)}")
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})

    def probe(path):
        parts = [s for s in path.strip("/").split("/") if s]
        parent = "/".join(parts[:-1])
        # The English version sits either at the bare parent path or under an
        # explicit /en/ segment; checking only one of them reports a false gap.
        candidates = [f"/{parent}/", f"/{parent}/en/"]
        for english in candidates:
            try:
                response = session.head("https://www.palantir.com" + english,
                                        allow_redirects=True, timeout=25)
            except Exception:
                continue
            alive = response.status_code == 200 and not urlparse(response.url).path.rstrip("/").endswith("/404")
            if alive:
                return path, english, False
        return path, candidates[0], True

    only = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for path, english, gone in pool.map(probe, paths):
            if gone:
                only.append(path)
                print(f"  no English version: {path} (probed {english})")
    with open(OUTPUT, "w", encoding="utf-8") as handle:
        json.dump(sorted(only), handle, ensure_ascii=False, indent=2)
    print(f"wrote {len(only)} locale-only path(s) to {OUTPUT}")


if __name__ == "__main__":
    main()
