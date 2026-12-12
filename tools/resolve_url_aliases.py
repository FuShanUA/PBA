#!/usr/bin/env python3
"""Resolve renamed palantir.com URLs onto pages the archive already holds.

Palantir restructured parts of the docs tree (for example
/docs/foundry/workshop/widgets-object-table/ became
/docs/foundry/workshop-widgets/object-table/). Pages scraped before the move
still link to the old path, so those clicks fall through to the live site even
though the content is sitting in the archive under the new slug.

This walks every stored page, collects the root-relative links that do not map
to an archived page, asks the live site where each one went, and records the
ones that land on a page we already have in data/url_aliases.json. server.py
and the front end both read that file.

Usage:
    python3 tools/resolve_url_aliases.py [--refresh] [--dry-run]
"""

import argparse
import json
import os
import posixpath
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INDEX_JSON = os.path.join(ROOT, "data", "index.json")
ALIAS_JSON = os.path.join(ROOT, "data", "url_aliases.json")
HREF_RE = re.compile(r'href="(/[^"#?]*)')
HOSTS = ("www.palantir.com", "palantir.com")
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) palantir-archive"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def archived_paths():
    """Return {normalized_url_path: slug} for every page the server can already
    resolve, on either host. Blog slugs and docs paths share the "/" root, but
    a collision only means we skip probing a path that already works."""
    with open(INDEX_JSON, encoding="utf-8") as handle:
        index = json.load(handle)
    known = {}
    for article in index.get("articles", []):
        url = article.get("u") or ""
        if not url or not article.get("hp"):
            continue
        parsed = urllib.parse.urlparse(url)
        if parsed.netloc not in HOSTS and parsed.netloc != "blog.palantir.com":
            continue
        key = posixpath.normpath(parsed.path)
        if key and key != "/":
            known[key] = article.get("s")
    return known


def collect_unmapped(known):
    """Every root-relative link target in the corpus that we cannot serve."""
    with open(INDEX_JSON, encoding="utf-8") as handle:
        index = json.load(handle)
    unmapped = {}
    for article in index.get("articles", []):
        for key in ("hp", "hz"):
            path = article.get(key)
            if not path:
                continue
            absolute = path if os.path.isabs(path) else os.path.join(ROOT, path)
            if not os.path.isfile(absolute):
                continue
            with open(absolute, encoding="utf-8", errors="ignore") as handle:
                html = handle.read()
            for href in HREF_RE.findall(html):
                target = posixpath.normpath(href)
                if not target or target == "/" or target in known:
                    continue
                unmapped.setdefault(target, 0)
                unmapped[target] += 1
    return unmapped


def live_target(path, hops=2):
    """Follow the live site's redirects and return the final palantir path."""
    url = "https://www.palantir.com" + path
    for _ in range(hops):
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT},
                                         method="HEAD")
        try:
            with OPENER.open(request, timeout=20) as response:
                location = response.headers.get("Location", "")
                if not location:
                    return posixpath.normpath(urllib.parse.urlparse(url).path)
        except urllib.error.HTTPError as error:
            location = error.headers.get("Location", "")
            if not location:
                return ""
        except Exception:
            return ""
        parsed = urllib.parse.urlparse(location)
        if parsed.netloc and parsed.netloc not in HOSTS:
            return ""
        url = urllib.parse.urljoin(url, location)
        time.sleep(0.1)
    return ""


def scan_archived(known, workers=8):
    """Find archived pages the live site has moved elsewhere.

    A renamed docs URL 308-redirects to its new path. When the archive still
    holds the page under the old path, links written in the new form have
    nothing to resolve to, so record new_path -> archived_old_path. This is the
    mirror image of live_target(): that one follows a link we cannot serve to a
    page we can, this one finds the pages whose own URL stopped being canonical.
    """
    local = threading.local()

    def session():
        current = getattr(local, "session", None)
        if current is None:
            current = requests.Session()
            current.headers.update({"User-Agent": USER_AGENT})
            local.session = current
        return current

    def check(path):
        try:
            response = session().head("https://www.palantir.com" + path + "/",
                                      allow_redirects=True, timeout=20)
        except Exception:
            return path, None
        if response.status_code != 200:
            return path, None
        final = posixpath.normpath(urllib.parse.urlparse(response.url).path)
        if final == path or final in known:
            return path, None
        return path, final

    targets = sorted(p for p in known if p.startswith("/docs/"))
    print("HEAD-probing %d archived docs urls with %d workers..."
          % (len(targets), workers))
    moved = {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for position, (path, final) in enumerate(executor.map(check, targets), 1):
            if final:
                moved[final] = path
            if position % 1000 == 0:
                print("  ...probed %d/%d" % (position, len(targets)), flush=True)
    return moved


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true",
                        help="re-probe paths already recorded as unresolvable")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--delay", type=float, default=0.15)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--scan-archived", action="store_true",
                        help="also HEAD every archived docs URL, to alias pages "
                             "the live site has moved away from the copy we hold")
    args = parser.parse_args(argv)

    known = archived_paths()
    unmapped = collect_unmapped(known)
    print("archived pages: %d, unmapped link targets: %d"
          % (len(known), len(unmapped)))

    existing = {}
    if os.path.isfile(ALIAS_JSON):
        try:
            with open(ALIAS_JSON, encoding="utf-8") as handle:
                existing = json.load(handle)
        except Exception:
            existing = {}

    aliases = dict(existing.get("aliases", {}))
    dead = set(existing.get("dead", []))
    aliases = {k: v for k, v in aliases.items() if k in unmapped}
    if not args.refresh:
        dead = {d for d in dead if d in unmapped}
    else:
        dead = set()

    todo = sorted(p for p in unmapped if p not in aliases and p not in dead)
    print("probing %d targets against the live site..." % len(todo))
    for position, path in enumerate(todo, 1):
        final = live_target(path)
        if final and final in known and final != path:
            aliases[path] = final
            print("  alias %s -> %s" % (path, final))
        else:
            dead.add(path)
        if position % 20 == 0:
            print("  ...%d/%d" % (position, len(todo)))
        time.sleep(args.delay)

    if args.scan_archived:
        moved = scan_archived(known, workers=args.workers)
        print("archived pages whose live URL moved: %d" % len(moved))
        for new_path, old_path in sorted(moved.items()):
            aliases[new_path] = old_path
            dead.discard(new_path)
            print("  alias %s -> %s" % (new_path, old_path))

    payload = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "aliases": dict(sorted(aliases.items())),
        "dead": sorted(dead),
    }
    print("aliases: %d, unresolvable: %d" % (len(aliases), len(dead)))
    if args.dry_run:
        return 0
    os.makedirs(os.path.dirname(ALIAS_JSON), exist_ok=True)
    with open(ALIAS_JSON, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
    print("wrote %s" % ALIAS_JSON)
    return 0


if __name__ == "__main__":
    sys.exit(main())
