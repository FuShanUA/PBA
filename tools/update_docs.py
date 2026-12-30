#!/usr/bin/env python3
"""Incremental updater for the English Palantir documentation archive."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from bs4 import BeautifulSoup

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITEMAP_PATH = os.path.join(ROOT, "data", "docs_sitemap.xml")
MANIFEST_PATH = os.path.join(ROOT, "data", "docs_manifest.json")
SUMMARY_PATH = os.path.join(ROOT, "data", "docs_update_summary.json")
HISTORY_PATH = os.path.join(ROOT, "data", "docs_update_history.json")
HISTORY_RETENTION_DAYS = 90
ANNOUNCEMENTS_STATE_PATH = os.path.join(ROOT, "data", "docs_announcements.json")
COMPLETION_PATH = os.path.join(ROOT, "data", "docs_completion.json")
LOCK_PATH = os.path.join(ROOT, "data", ".docs_update.lock")
CONTENT_DIR = os.path.join(ROOT, "content", "docs")
ANNOUNCEMENTS_SLUG = "foundry-announcements"
ANNOUNCEMENTS_URL = "https://www.palantir.com/docs/foundry/announcements/"
PRODUCT_PREFIXES = ("/docs/foundry/", "/docs/apollo/", "/docs/gotham/")
STASH_SUFFIX = ".prev"
EXCLUDED_PATHS = {
    "/docs/foundry/",
    "/docs/apollo/",
    "/docs/gotham/",
    "/docs/foundry/search/",
    "/docs/apollo/search/",
    "/docs/gotham/search/",
}


def log(message):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {message}", flush=True)


def sitemap_shard_url(index):
    if index == 0:
        return "https://www.palantir.com/docs/sitemap.xml"
    return f"https://www.palantir.com/docs/sitemap-{index}.xml"


def fetch_sitemap(max_shards=20, write=True):
    """Merge every docs sitemap shard into one urlset.

    Each shard holds at most 5000 <loc> entries and the overflow lives in
    sitemap-1.xml, sitemap-2.xml, and so on. Reading only sitemap.xml kept
    roughly a third of the docs out of the updater's candidate set.
    """
    blocks = []
    seen = set()
    shards = 0
    for index in range(max_shards):
        request = urllib.request.Request(
            sitemap_shard_url(index),
            headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                xml = response.read().decode("utf-8")
        except urllib.error.URLError:
            if index == 0:
                raise
            break
        added = 0
        for block in re.findall(r"<url>.*?</url>", xml, re.DOTALL):
            loc = re.search(r"<loc>([^<]+)</loc>", block)
            if not loc or loc.group(1) in seen:
                continue
            seen.add(loc.group(1))
            blocks.append(block)
            added += 1
        # A missing shard redirects to a page with no <url> entries, and a
        # repeated shard adds nothing new. Either ends the sequence.
        if not added:
            break
        shards += 1
    if not blocks:
        raise RuntimeError("docs sitemap returned no URL entries")
    merged = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(blocks)
        + "\n</urlset>\n"
    )
    log(f"Docs sitemap: {shards} shard(s), {len(blocks)} URL entries")
    if write:
        os.makedirs(os.path.dirname(SITEMAP_PATH), exist_ok=True)
        with open(SITEMAP_PATH, "w", encoding="utf-8") as f:
            f.write(merged)
    return merged


def parse_sitemap(xml):
    entries = {}
    for block in re.findall(r"<url>(.*?)</url>", xml, re.DOTALL):
        loc = re.search(r"<loc>(https?://[^<]+)</loc>", block)
        lastmod = re.search(r"<lastmod>([^<]+)</lastmod>", block)
        if not loc:
            continue
        parsed = urlparse(loc.group(1))
        path = parsed.path
        # Language sitemap entries only reveal the canonical English URL.
        # The localized page itself is never fetched.
        if path.startswith("/docs/zh/"):
            path = path.replace("/docs/zh/", "/docs/", 1)
        elif path.startswith(("/docs/jp/", "/docs/kr/")):
            continue
        path = path.rstrip("/") + "/"
        if not path.startswith(PRODUCT_PREFIXES) or path in EXCLUDED_PATHS:
            continue
        url = f"https://www.palantir.com{path}"
        slug = path.removeprefix("/docs/").rstrip("/").replace("/", "-")
        entries[slug] = {
            "url": url,
            "lastmod": lastmod.group(1) if lastmod else "",
        }
    return entries


def lastmod_day(value):
    """Date part of a sitemap timestamp.

    The shards stamp the same release milliseconds apart, so comparing whole
    timestamps turns one release into thousands of false change candidates.
    """
    return (value or "")[:10]


def local_pages():
    pages = {}
    if not os.path.isdir(CONTENT_DIR):
        return pages
    for slug in os.listdir(CONTENT_DIR):
        meta_path = os.path.join(CONTENT_DIR, slug, "meta.json")
        page_path = os.path.join(CONTENT_DIR, slug, "page.html")
        if not os.path.isfile(meta_path) or not os.path.isfile(page_path):
            continue
        try:
            with open(meta_path, encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            continue
        url = meta.get("url", "")
        parsed = urlparse(url)
        if parsed.netloc not in ("palantir.com", "www.palantir.com"):
            continue
        path = parsed.path.rstrip("/") + "/"
        canonical_url = f"https://www.palantir.com{path}"
        expected_slug = path.removeprefix("/docs/").rstrip("/").replace("/", "-")
        if expected_slug == slug and path.startswith(PRODUCT_PREFIXES):
            pages[slug] = canonical_url
    return pages


def file_digest(path):
    if not os.path.isfile(path):
        return None
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def remote_page_header(session, url, etag=None):
    """Return the remote ETag, or None when the page is unchanged."""
    headers = {}
    if etag:
        headers["If-None-Match"] = etag
    response = session.head(
        url,
        allow_redirects=True,
        timeout=20,
        headers=headers,
    )
    if response.status_code == 304:
        return etag
    if response.status_code != 200:
        raise RuntimeError(f"HEAD {url} returned {response.status_code}")
    return response.headers.get("ETag")


def select_changed_pages(slugs, manifest, sitemap_entries, workers=12):
    """Use ETags to find pages whose body actually changed.

    Palantir rewrites the sitemap's <lastmod> for every page during a docs
    release, so lastmod alone cannot distinguish a real page change from a
    metadata-only bump. A conditional HEAD request returns 304 for unchanged
    pages and avoids downloading the page body.
    """
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"})
    changed = set()
    errors = []

    def check(slug):
        entry = manifest["entries"].setdefault(slug, {})
        url = sitemap_entries[slug]["url"]
        old_etag = entry.get("etag")
        new_etag = remote_page_header(session, url, old_etag)
        return slug, old_etag, new_etag

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(check, slug): slug for slug in slugs}
        for future in as_completed(futures):
            slug = futures[future]
            try:
                checked_slug, old_etag, new_etag = future.result()
                entry = manifest["entries"][checked_slug]
                if new_etag:
                    entry["etag"] = new_etag
                if old_etag is not None and (new_etag is None or new_etag != old_etag):
                    changed.add(checked_slug)
            except Exception as exc:
                errors.append((slug, str(exc)))

    if errors:
        log(f"ETag check errors: {len(errors)}")
        for slug, error in errors[:10]:
            log(f"  {slug}: {error}")
    return changed, errors


def recover_stashed_pages():
    """Put back any page left in a stash by an interrupted run."""
    if not os.path.isdir(CONTENT_DIR):
        return 0
    recovered = 0
    for slug in os.listdir(CONTENT_DIR):
        page_dir = os.path.join(CONTENT_DIR, slug)
        if not os.path.isdir(page_dir):
            continue
        for filename in ("page.html", "page_zh.html"):
            stash = os.path.join(page_dir, filename + STASH_SUFFIX)
            if not os.path.isfile(stash):
                continue
            live = os.path.join(page_dir, filename)
            if os.path.isfile(live):
                os.remove(stash)
            else:
                os.replace(stash, live)
                recovered += 1
    return recovered


def stash_changed_pages(slugs):
    """Move the current copies aside so the fetcher treats them as missing.

    Returns {slug: digest of the previous page.html}. Deleting the files
    outright lost every page whose re-fetch failed, and forced a full
    re-translation even when the page body had not moved.
    """
    stashed = {}
    for slug in slugs:
        page = os.path.join(CONTENT_DIR, slug, "page.html")
        zh = os.path.join(CONTENT_DIR, slug, "page_zh.html")
        digest = file_digest(page)
        moved = False
        if os.path.isfile(page):
            os.replace(page, page + STASH_SUFFIX)
            moved = True
        if os.path.isfile(zh):
            os.replace(zh, zh + STASH_SUFFIX)
            moved = True
        if moved or digest:
            stashed[slug] = digest
    return stashed


def resolve_stashed_pages(stashed):
    """Compare each re-fetched page against its stash and clean up.

    Identical bodies keep the existing translation, so a sitemap-wide
    lastmod bump no longer costs a full re-translation. A page that did not
    come back is restored from the stash instead of being left empty.
    """
    identical = set()
    restored = set()
    for slug, digest in stashed.items():
        page = os.path.join(CONTENT_DIR, slug, "page.html")
        zh = os.path.join(CONTENT_DIR, slug, "page_zh.html")
        page_prev = page + STASH_SUFFIX
        zh_prev = zh + STASH_SUFFIX
        if not os.path.isfile(page):
            if os.path.isfile(page_prev):
                os.replace(page_prev, page)
                restored.add(slug)
            if os.path.isfile(zh_prev):
                os.replace(zh_prev, zh)
            continue
        if digest and file_digest(page) == digest:
            identical.add(slug)
            if os.path.isfile(zh_prev) and not os.path.isfile(zh):
                os.replace(zh_prev, zh)
        elif os.path.isfile(page_prev):
            # The body genuinely moved. Keep the superseded revision browsable
            # instead of discarding it with the stash.
            from tools.page_history import snapshot
            snapshot(os.path.dirname(page), {"page.html": page_prev, "page_zh.html": zh_prev})
        if os.path.isfile(page_prev):
            os.remove(page_prev)
        if os.path.isfile(zh_prev):
            os.remove(zh_prev)
    return identical, restored


def load_manifest():
    if not os.path.exists(MANIFEST_PATH):
        return {"source": "docs", "last_scan": "", "entries": {}}
    with open(MANIFEST_PATH, encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("entries", {})
    return data


def load_unavailable_slugs(max_age_seconds=86400):
    if not os.path.exists(COMPLETION_PATH):
        return set()
    if time.time() - os.stat(COMPLETION_PATH).st_mtime > max_age_seconds:
        return set()
    try:
        with open(COMPLETION_PATH, encoding="utf-8") as f:
            completion = json.load(f)
    except Exception:
        return set()
    unavailable = set()
    for failure in completion.get("failures", []):
        url = failure[0] if isinstance(failure, list) else failure.get("url", "")
        status = failure[1] if isinstance(failure, list) else failure.get("status", "")
        if status != "no-content":
            continue
        path = urlparse(url).path
        slug = path.removeprefix("/docs/").rstrip("/").replace("/", "-")
        if slug:
            unavailable.add(slug)
    return unavailable


def detect_retired(pages, sitemap_entries, workers=10):
    """Find archived pages the upstream site no longer serves.

    A page that disappears from the sitemap is never ETag-checked again, so a
    retired page would otherwise stay in the archive looking current. Pages
    still listed are left alone; only the unlisted ones need probing.
    """
    candidates = sorted(set(pages) - set(sitemap_entries))
    if not candidates:
        return set(), set()
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"})
    retired, alive = set(), set()

    def probe(slug):
        response = session.head(pages[slug], allow_redirects=True, timeout=25)
        path = urlparse(response.url).path.rstrip("/")
        return slug, response.status_code == 404 or path.endswith("/404")

    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {executor.submit(probe, slug): slug for slug in candidates}
        for future in as_completed(futures):
            slug = futures[future]
            try:
                checked, gone = future.result()
            except Exception:
                continue
            (retired if gone else alive).add(checked)
    log(f"Retired-page probe: {len(candidates)} unlisted, {len(retired)} gone, {len(alive)} still live")
    return retired, alive


def save_manifest(manifest, sitemap_entries, pages, unavailable_slugs, stale_slugs=(),
                  retired_slugs=()):
    now = datetime.now(timezone.utc).isoformat()
    entries = manifest.setdefault("entries", {})
    for slug, url in pages.items():
        info = sitemap_entries.get(slug, {})
        entry = entries.setdefault(slug, {})
        # A page restored from its stash after a failed fetch still holds the
        # older revision, so keep the older lastmod and retry it on a later run.
        if slug in stale_slugs:
            lastmod = entry.get("lastmod", "")
        else:
            lastmod = info.get("lastmod", entry.get("lastmod", ""))
        entry.update(
            {
                "url": url,
                "lastmod": lastmod,
                "status": "retired" if slug in retired_slugs else "ok",
                "last_checked": now,
            }
        )
    for slug, info in sitemap_entries.items():
        if slug in pages:
            continue
        entry = entries.setdefault(slug, {})
        entry.update(
            {
                "url": info["url"],
                "lastmod": info.get("lastmod", ""),
                "status": "unavailable" if slug in unavailable_slugs else entry.get("status", "missing"),
                "last_checked": now,
            }
        )
    manifest["last_scan"] = now
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")


def run_command(command, label):
    log(f"{label}...")
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    for line in process.stdout:
        if line.strip():
            log(line.rstrip())
    process.wait()
    if process.returncode != 0:
        raise RuntimeError(f"{label} failed: exit code {process.returncode}")


def missing_translation_count():
    missing = 0
    for slug in local_pages():
        zh_path = os.path.join(CONTENT_DIR, slug, "page_zh.html")
        if not (os.path.isfile(zh_path) and os.path.getsize(zh_path) > 200):
            missing += 1
    return missing


def read_audit_count():
    path = os.path.join(ROOT, "data", "translation_audit.json")
    try:
        with open(path, encoding="utf-8") as f:
            return int(json.load(f).get("count", 0))
    except Exception:
        return None


def parse_announcement_entries(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        soup = BeautifulSoup(f.read(), "html.parser")
    container = soup.select_one('div[class*="ptcom-design__markdownDoc__"]') or soup.body
    if container is None:
        return []

    entries = []
    for heading in container.find_all("h2"):
        title = heading.get_text(" ", strip=True)
        if not title:
            continue
        date_paragraph = heading.find_next_sibling("p")
        date_text = date_paragraph.get_text(" ", strip=True) if date_paragraph else ""
        date_match = re.search(r"Date published:\s*(\d{4}-\d{2}-\d{2})", date_text)
        if not date_match:
            continue

        anchor = ""
        link = heading.find("a", href=True)
        if link and link.get("href", "").startswith("#"):
            anchor = link["href"]
        elif heading.get("id"):
            anchor = "#" + heading["id"]
        url = ANNOUNCEMENTS_URL + anchor if anchor else ANNOUNCEMENTS_URL
        entries.append(
            {
                "title": title,
                "date": date_match.group(1),
                "url": url,
            }
        )
    return entries


def translated_announcement_titles(path):
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        soup = BeautifulSoup(f.read(), "html.parser")
    container = soup.select_one('div[class*="ptcom-design__markdownDoc__"]') or soup.body
    if container is None:
        return {}

    titles = {}
    for heading in container.find_all("h2"):
        link = heading.find("a", href=True)
        anchor = ""
        if link and link.get("href", "").startswith("#"):
            anchor = link["href"]
        elif heading.get("id"):
            anchor = "#" + heading["id"]
        if anchor:
            titles[anchor] = heading.get_text(" ", strip=True)
    return titles


def load_announcement_state():
    local_path = os.path.join(CONTENT_DIR, ANNOUNCEMENTS_SLUG, "page.html")
    if os.path.isfile(ANNOUNCEMENTS_STATE_PATH):
        with open(ANNOUNCEMENTS_STATE_PATH, encoding="utf-8") as f:
            state = json.load(f)
        state.setdefault("entries", [])
        return state
    return {"entries": parse_announcement_entries(local_path)}


def collect_new_announcements():
    state = load_announcement_state()
    known = {(entry["title"], entry["date"]) for entry in state["entries"]}
    current = parse_announcement_entries(
        os.path.join(CONTENT_DIR, ANNOUNCEMENTS_SLUG, "page.html")
    )
    translated_titles = translated_announcement_titles(
        os.path.join(CONTENT_DIR, ANNOUNCEMENTS_SLUG, "page_zh.html")
    )
    for entry in current:
        anchor = entry["url"].removeprefix(ANNOUNCEMENTS_URL)
        if anchor in translated_titles:
            entry["title_zh"] = translated_titles[anchor]
    new_entries = [
        entry for entry in current if (entry["title"], entry["date"]) not in known
    ]
    state["entries"] = current
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    with open(ANNOUNCEMENTS_STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return new_entries


def update_docs(workers=3, translate=True, check_all_etags=False):
    recovered = recover_stashed_pages()
    if recovered:
        log(f"Recovered {recovered} page(s) left in a stash by an earlier run")
    xml = fetch_sitemap()
    sitemap_entries = parse_sitemap(xml)
    before = local_pages()
    manifest = load_manifest()
    first_run = not manifest.get("entries")
    recent_unavailable = load_unavailable_slugs()
    for slug in recent_unavailable:
        if slug not in sitemap_entries or slug in before:
            continue
        entry = manifest["entries"].setdefault(slug, {})
        if entry.get("status") != "ok":
            entry.setdefault("lastmod", sitemap_entries[slug].get("lastmod", ""))
            entry["status"] = "unavailable"

    new_candidates = []
    for slug, info in sitemap_entries.items():
        if slug in before:
            continue
        entry = manifest["entries"].get(slug, {})
        same_unavailable = (
            entry.get("status") == "unavailable"
            and lastmod_day(entry.get("lastmod")) == lastmod_day(info.get("lastmod"))
        )
        if not same_unavailable:
            new_candidates.append(slug)
    lastmod_changed_candidates = []
    if not first_run:
        for slug in sitemap_entries:
            if slug not in before:
                continue
            old_lastmod = manifest["entries"].get(slug, {}).get("lastmod", "")
            new_lastmod = sitemap_entries[slug].get("lastmod", "")
            if (new_lastmod and old_lastmod
                    and lastmod_day(new_lastmod) != lastmod_day(old_lastmod)):
                lastmod_changed_candidates.append(slug)

    if check_all_etags:
        # Palantir does change page bodies without bumping <lastmod>, and
        # entries recorded before ETag tracking have no lastmod at all, so a
        # lastmod-only filter lets those pages drift indefinitely. Sweep every
        # local page instead. The first sweep only records ETags; changes
        # surface from the second run onwards.
        sweep = sorted(set(lastmod_changed_candidates)
                       | {slug for slug in before if slug in sitemap_entries})
        log(f"ETag sweep over all {len(sweep)} local pages")
        lastmod_changed_candidates = sweep

    changed_candidates = set()
    etag_errors = []
    if lastmod_changed_candidates:
        changed_candidates, etag_errors = select_changed_pages(
            lastmod_changed_candidates,
            manifest,
            sitemap_entries,
            workers=max(1, min(workers * 4, 16)),
        )

    # Palantir rewrites <lastmod> across the whole sitemap on every docs
    # release, so a lastmod diff says nothing about the page body. ETags now
    # filter out metadata-only bumps before any page body is downloaded.
    stashed = stash_changed_pages(changed_candidates)

    log(
        f"Docs sitemap: {len(sitemap_entries)} English pages; "
        f"new={len(new_candidates)} lastmod_changed={len(lastmod_changed_candidates)} "
        f"etag_changed={len(changed_candidates)}"
    )

    fetch_updates = bool(new_candidates or changed_candidates)
    if fetch_updates:
        run_command(
            [sys.executable, os.path.join(ROOT, "complete_docs.py"), "--workers", str(workers)],
            "Fetching new and changed documentation",
        )
        run_command([sys.executable, os.path.join(ROOT, "gen_docs_json.py")], "Rebuilding docs index")
    else:
        log("No documentation updates found.")

    restored = set()
    if stashed:
        identical, restored = resolve_stashed_pages(stashed)
        changed_candidates = [
            slug for slug in changed_candidates if slug not in identical and slug not in restored
        ]
        log(
            f"Re-checked {len(stashed)} changed candidate(s): "
            f"{len(identical)} byte-identical (translation kept), "
            f"{len(restored)} restored after a failed fetch, "
            f"{len(changed_candidates)} genuinely changed"
        )

    missing_before = missing_translation_count()
    translation = {
        "enabled": translate,
        "status": "skipped" if not translate else "not-run",
        "missing_before": missing_before,
    }
    if translate:
        translation_error = None
        try:
            run_command(
                [
                    sys.executable,
                    os.path.join(ROOT, "tools", "translation_forever.py"),
                    "--workers",
                    str(workers),
                    "--max-rounds",
                    "5",
                ],
                "Translating documentation",
            )
        except RuntimeError as e:
            translation_error = str(e)
            log(f"Documentation translation failed: {translation_error}")

        # Refresh titles after translation even when a round fails, because
        # completed pages should still become visible in the index.
        run_command(
            [sys.executable, os.path.join(ROOT, "gen_docs_json.py")],
            "Refreshing docs index after translation",
        )
        run_command(
            [
                sys.executable,
                os.path.join(ROOT, "tools", "audit_partial_translations.py"),
                "--output",
                "data/translation_audit.json",
            ],
            "Auditing documentation translations",
        )
        missing_after = missing_translation_count()
        audit_count = read_audit_count()
        translation.update(
            {
                "status": (
                    "failed"
                    if translation_error or missing_after or audit_count is None or audit_count
                    else "ok"
                ),
                "missing_after": missing_after,
                "translated": max(0, missing_before - missing_after),
                "audit_count": audit_count,
            }
        )
        if translation_error:
            translation["error"] = translation_error

    if fetch_updates or translation.get("translated"):
        # Translated pages are written with fresh wrappers, so re-apply the
        # archive-relative links, source link and section title to both copies.
        run_command(
            [sys.executable, os.path.join(ROOT, "tools", "normalize_docs_pages.py")],
            "Normalizing docs pages",
        )
        run_command([sys.executable, os.path.join(ROOT, "gen_docs_json.py")], "Rebuilding docs index")

    after = local_pages()
    new_slugs = sorted(set(after) - set(before))
    changed_slugs = [slug for slug in changed_candidates if slug in after]
    unavailable_slugs = load_unavailable_slugs()
    announcement_updates = collect_new_announcements()
    retired_slugs, _still_live = detect_retired(after, sitemap_entries)
    save_manifest(manifest, sitemap_entries, after, unavailable_slugs, restored,
                  retired_slugs=retired_slugs)

    summary = {
        "new": len(new_slugs),
        "changed": len(changed_slugs),
        "retired": len(retired_slugs),
        "retired_slugs": sorted(retired_slugs),
        "announcement_count": len(announcement_updates),
        "announcement_updates": announcement_updates,
        "new_slugs": new_slugs,
        "changed_slugs": changed_slugs,
        "has_updates": bool(new_slugs or changed_slugs or announcement_updates
                            or retired_slugs),
        "translation": translation,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    with open(SUMMARY_PATH, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
        f.write("\n")
    record_update_history(summary)
    return summary


def record_update_history(summary):
    """Keep a window of update events rather than only the latest scan.

    latest.html renders its docs panel from this file. The per-run summary is
    rewritten by every scan, so a quiet day used to erase the updates the
    previous day had just reported.
    """
    if not summary.get("has_updates"):
        return
    runs = []
    if os.path.isfile(HISTORY_PATH):
        try:
            with open(HISTORY_PATH, encoding="utf-8") as f:
                runs = json.load(f).get("runs", [])
        except Exception:
            runs = []
    cutoff = (datetime.now(timezone.utc) - timedelta(days=HISTORY_RETENTION_DAYS)).isoformat()
    runs = [run for run in runs if (run.get("updated_at") or "") >= cutoff]
    runs.append(
        {
            "updated_at": summary["updated_at"],
            "new": summary["new"],
            "changed": summary["changed"],
            "new_slugs": summary["new_slugs"],
            "changed_slugs": summary["changed_slugs"],
            "announcement_updates": summary["announcement_updates"],
        }
    )
    runs.sort(key=lambda run: run["updated_at"])
    with open(HISTORY_PATH, "w", encoding="utf-8") as f:
        json.dump({"runs": runs, "updated_at": summary["updated_at"]}, f, ensure_ascii=False, indent=2)
        f.write("\n")


def seed_etags(workers=16):
    """Record ETag baselines for archived pages that have none.

    select_changed_pages only reports a difference against an existing ETag,
    so a page that just came under sitemap coverage would sit out its first
    release. This records the baseline without stashing or re-fetching anything.
    """
    manifest = load_manifest()
    entries = manifest.setdefault("entries", {})
    pages = local_pages()
    targets = sorted(slug for slug in pages if not entries.get(slug, {}).get("etag"))
    log(f"Seeding ETag baselines for {len(targets)} page(s)")
    if not targets:
        return {"seeded": 0, "no_etag": 0, "errors": 0}

    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"})
    seeded = 0
    no_etag = []
    errors = []

    def head(slug):
        url = pages[slug]
        response = session.head(url, allow_redirects=True, timeout=25)
        return slug, response, url

    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {executor.submit(head, slug): slug for slug in targets}
        for future in as_completed(futures):
            slug = futures[future]
            try:
                checked_slug, response, url = future.result()
                path = urlparse(url).path.rstrip("/")
                # A retired page redirects to /docs/404; its ETag describes the
                # error page and would become a misleading baseline. The site
                # also drops the trailing slash, so compare normalized paths.
                if (response.status_code != 200
                        or urlparse(response.url).path.rstrip("/") != path):
                    no_etag.append(checked_slug)
                    continue
                etag = response.headers.get("ETag")
                if not etag:
                    no_etag.append(checked_slug)
                    continue
                entry = entries.setdefault(checked_slug, {})
                entry["etag"] = etag
                entry.setdefault("url", url)
                seeded += 1
            except Exception as exc:
                errors.append((slug, str(exc)[:80]))

    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    log(f"ETag baselines: seeded={seeded} unavailable={len(no_etag)} errors={len(errors)}")
    for slug, error in errors[:10]:
        log(f"  {slug}: {error}")
    return {"seeded": seeded, "no_etag": len(no_etag), "errors": len(errors)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--no-translate", action="store_true")
    parser.add_argument("--check-all-etags", action="store_true",
                        help="ETag-check every local page, not only those whose "
                             "sitemap lastmod moved; catches content drift the "
                             "sitemap does not report")
    parser.add_argument("--seed-etags", action="store_true",
                        help="record ETag baselines for archived pages that have "
                             "none, without fetching or re-translating anything")
    args = parser.parse_args()
    os.makedirs(os.path.dirname(LOCK_PATH), exist_ok=True)
    # The scheduled run and a manual backfill both stash and rewrite the same
    # page directories, so only one of them may hold the archive at a time.
    with open(LOCK_PATH, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("Another docs update is already running; skipping this run.")
            return
        if args.seed_etags:
            seed_etags(workers=max(1, min(args.workers * 4, 16)))
            return
        summary = update_docs(args.workers, translate=not args.no_translate,
                              check_all_etags=args.check_all_etags)
        log(
            f"Docs update complete: new={summary['new']} changed={summary['changed']} "
            f"translation={summary['translation']['status']}"
        )


if __name__ == "__main__":
    main()
