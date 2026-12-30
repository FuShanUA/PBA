#!/usr/bin/env python3
"""Incremental scan: check all sources for new content, download, translate, update index.

Usage:
  python3 incremental_scan.py              # scan all sources
  python3 incremental_scan.py --source blog    # scan only blog
  python3 incremental_scan.py --source website # scan only website
  python3 incremental_scan.py --source docs    # scan only docs
  python3 incremental_scan.py --dry-run    # report new content without downloading
  python3 incremental_scan.py --push       # auto git add, commit, push after update
"""

import fcntl, json, re, os, sys, time, hashlib, urllib.request, argparse, subprocess
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from scrapers.translate_parallel import extract_article_content, translate_file
from scrapers.website_taxonomy import should_exclude
from tools.update_docs import fetch_sitemap as fetch_docs_sitemap
from tools.update_docs import parse_sitemap as parse_docs_sitemap

# Paths written by the scrapers, translators and build.py. The push step stages
# only these so untracked user work is never swept into an automated commit.
GENERATED_PATHS = (
    "data", "content", "articles",
    "index.json", "page_data.json", "classified_articles.json",
)


def sync_translated_title(path, title, update_heading=False):
    """Keep the local page heading aligned with the source-index title."""
    if not title or not os.path.isfile(path):
        return None
    with open(path, encoding='utf-8') as f:
        html = f.read()
    updated = html
    changed = False
    title_match = re.search(r'<title[^>]*>(.*?)</title>', updated, re.I | re.S)
    if title_match:
        current = re.sub(r'\s+', ' ', title_match.group(1)).strip()
        if current != re.sub(r'\s+', ' ', title).strip():
            updated = updated[:title_match.start()] + f'<title>{title}</title>' + updated[title_match.end():]
            changed = True
    else:
        head_match = re.search(r'<head\b[^>]*>', updated, re.I)
        if head_match:
            updated = updated[:head_match.end()] + f'<title>{title}</title>' + updated[head_match.end():]
            changed = True
    h1_match = re.search(r'<h1\b[^>]*>(.*?)</h1>', updated, re.I | re.S)
    if update_heading and h1_match:
        current = re.sub(r'<[^>]+>', '', h1_match.group(1))
        current = re.sub(r'\s+', ' ', current).strip()
        if current != re.sub(r'\s+', ' ', title).strip():
            updated = updated[:h1_match.start()] + f'<h1>{title}</h1>' + updated[h1_match.end():]
            changed = True
    if not changed:
        return title
    with open(path, 'w', encoding='utf-8') as f:
        f.write(updated)
    return title

def log(msg):
    print(f'[{datetime.now().strftime("%H:%M:%S")}] {msg}', flush=True)

# === BLOG SCANNER ===

def medium_post_id(slug):
    """Medium's stable post id, the trailing 12 hex characters of a slug."""
    match = re.search(r"([0-9a-f]{12})$", slug or "")
    return match.group(1) if match else None


def scan_blog(dry_run=False):
    """Check blog.palantir.com for new articles via Medium RSS feed."""
    log('--- Scanning Blog (Medium RSS) ---')
    blog_json_path = os.path.join(ROOT, 'data', 'sources', 'blog.json')
    with open(blog_json_path) as f:
        blog_data = json.load(f)
    existing_slugs = {a['s'] for a in blog_data['articles']}
    existing_ids = {medium_post_id(a['s']) for a in blog_data['articles']}
    existing_ids.discard(None)

    # Fetch RSS feed
    rss_url = 'https://blog.palantir.com/feed'
    try:
        req = urllib.request.Request(rss_url, headers={
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'
        })
        with urllib.request.urlopen(req, timeout=30) as resp:
            rss = resp.read().decode('utf-8')
    except Exception as e:
        log(f'  Failed to fetch RSS: {e}')
        return []

    # Parse RSS items
    items = re.findall(r'<item>(.*?)</item>', rss, re.DOTALL)
    new_articles = []
    for item in items:
        link_m = re.search(r'<link>(.*?)</link>', item)
        title_m = re.search(r'<title><!\[CDATA\[(.*?)\]\]></title>|<title>(.*?)</title>', item)
        date_m = re.search(r'<pubDate>(.*?)</pubDate>', item)
        if not link_m:
            continue
        url = link_m.group(1).strip()
        from urllib.parse import urlparse as _up
        path = _up(url).path
        slug = path.rstrip("/").split("/")[-1]
        if not slug or slug in existing_slugs:
            continue
        # Medium serves the same post under URL variants: a ﬁ ligature, or a
        # line-break hyphen inside a word. The trailing post id is stable, so
        # dedup on it instead of the slug and stop archiving the same post twice.
        post_id = medium_post_id(slug)
        if post_id and post_id in existing_ids:
            log(f'  Already archived under a different URL variant: {slug}')
            continue
        if title_m:
            title = title_m.group(1) or title_m.group(2) or ''
        date = ''
        if date_m:
            try:
                dt = datetime.strptime(date_m.group(1).strip(), '%a, %d %b %Y %H:%M:%S %Z')
                date = dt.strftime('%Y-%m-%d')
            except:
                pass
        new_articles.append({
            's': slug, 'u': url, 't': title, 'd': date,
            'source': 'blog'
        })
        if post_id:
            existing_ids.add(post_id)
        log(f'  NEW: {slug} ({date})')

    if not new_articles:
        log('  No new blog articles found.')
    elif dry_run:
        log(f'  Found {len(new_articles)} new articles (dry run, not downloading)')
    else:
        log(f'  Found {len(new_articles)} new articles. Downloading...')
        download_blog_articles(new_articles, blog_data)
        with open(blog_json_path, 'w', encoding='utf-8') as f:
            json.dump(blog_data, f, ensure_ascii=False, indent=2)

    return new_articles


def download_blog_articles(new_articles, blog_data):
    """Download new blog article HTML and extract data."""
    for a in new_articles:
        slug = a['s']
        url = a['u']
        article_dir = os.path.join(ROOT, 'articles', slug)
        os.makedirs(article_dir, exist_ok=True)
        html_path = os.path.join(article_dir, 'reader.html')
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'
            })
            with urllib.request.urlopen(req, timeout=30) as resp:
                html = resp.read().decode('utf-8')
            with open(html_path, 'w', encoding='utf-8') as f:
                f.write(html)
            # Extract thumbnail
            th_m = re.search(r'<meta property="og:image" content="([^"]+)"', html)
            th = th_m.group(1) if th_m else ''
            # Extract description
            desc_m = re.search(r'<meta property="og:description" content="([^"]+)"', html)
            desc = desc_m.group(1) if desc_m else ''
            # Add to blog data
            entry = {
                't': a['t'], 'tt': a['t'], 'd': a['d'], 's': slug, 'u': url,
                'bc': [], 'sc': {}, 'th': th, 'ds': desc, 'sn': desc,
                'hp': f'articles/{slug}/reader.html'
            }
            blog_data['articles'].append(entry)
            log(f'  Downloaded: {slug}')
        except Exception as e:
            log(f'  FAILED to download {slug}: {e}')


# === WEBSITE SCANNER ===

def scan_website(dry_run=False):
    """Check palantir.com sitemap for new pages."""
    log('--- Scanning Website (sitemap) ---')
    ws_json_path = os.path.join(ROOT, 'data', 'sources', 'website.json')
    with open(ws_json_path) as f:
        ws_data = json.load(f)
    existing_slugs = {a['s'] for a in ws_data['articles']}

    # Fetch sitemap
    sitemap_url = 'https://www.palantir.com/sitemap.xml'
    try:
        req = urllib.request.Request(sitemap_url, headers={
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'
        })
        with urllib.request.urlopen(req, timeout=30) as resp:
            sitemap = resp.read().decode('utf-8')
    except Exception as e:
        log(f'  Failed to fetch sitemap: {e}')
        return []

    # Parse URLs from sitemap
    urls = re.findall(r'<loc>(https://www\.palantir\.com/[^<]+)</loc>', sitemap)
    new_urls = []
    for url in urls:
        path = urlparse(url).path
        # Shared with scrape_website.py so both scanners agree on what is a
        # content page (nav pages, conversion pages, shareholder-letter
        # selectors, localized variants).
        if should_exclude(path):
            continue
        slug = path.strip('/').replace('/', '-')
        if not slug or slug in existing_slugs:
            continue
        new_urls.append((slug, url))

    if not new_urls:
        log('  No new website pages found.')
    elif dry_run:
        log(f'  Found {len(new_urls)} new pages (dry run):')
        for slug, url in new_urls[:20]:
            log(f'    {slug} -> {url}')
    else:
        log(f'  Found {len(new_urls)} new pages. Use scrape_website.py to download them.')
        log('  (Website scraping requires Playwright. Run: python3 scrapers/scrape_website.py)')

    return new_urls



# === DOCS SCANNER ===

def scan_docs(dry_run=False):
    """Check palantir.com/docs sitemap for new documentation pages."""
    log('--- Scanning Docs (sitemap) ---')
    docs_json_path = os.path.join(ROOT, 'data', 'sources', 'docs.json')
    if not os.path.exists(docs_json_path):
        log('  docs.json not found, skipping docs scan')
        return []
    with open(docs_json_path) as f:
        docs_data = json.load(f)
    existing_slugs = {a['s'] for a in docs_data['articles']}
    # The docs updater also records pages it tried but could not fetch
    # (status "unavailable"). They have no content directory, so docs.json
    # alone would report them as new on every dry run.
    manifest_path = os.path.join(ROOT, 'data', 'docs_manifest.json')
    if os.path.exists(manifest_path):
        with open(manifest_path) as f:
            existing_slugs |= set(json.load(f).get('entries', {}))

    # Read every sitemap shard through the updater's own parser so a dry run
    # and the real run agree on what counts as new.
    try:
        entries = parse_docs_sitemap(fetch_docs_sitemap(write=False))
    except Exception as e:
        log(f'  Failed to fetch docs sitemap: {e}')
        return []

    new_pages = [
        (slug, info['url'])
        for slug, info in sorted(entries.items())
        if slug not in existing_slugs
    ]

    if not new_pages:
        log('  No new docs pages found.')
    elif dry_run:
        log(f'  Found {len(new_pages)} new docs pages (dry run):')
        for slug, url in new_pages[:20]:
            log(f'    {slug} -> {url}')
    else:
        log(f'  Found {len(new_pages)} new docs pages. Use scrape_docs.py to download them.')
        log('  (Docs scraping requires Playwright. Run: python3 scrapers/scrape_docs.py --scrape)')

    return new_pages


# === TRANSLATION ===

def _translation_is_stale(source, slug, source_path, zh_path):
    """Compare the translator's recorded source hash with the current article.

    mtime is not usable here: a title repair rewrites the Chinese page after a
    scrape, which would make an outdated body look current.
    """
    cache_path = os.path.join(ROOT, 'data', 'translation_cache', f'{source}-{slug}.json')
    if not os.path.isfile(cache_path):
        return os.path.getmtime(zh_path) < os.path.getmtime(source_path)
    try:
        with open(cache_path, encoding='utf-8') as f:
            recorded = json.load(f).get('source_sha256')
        with open(source_path, encoding='utf-8') as f:
            content = extract_article_content(f.read()) or ''
        return recorded != hashlib.sha256(content.encode('utf-8')).hexdigest()
    except Exception:
        return True


def _translate_source_articles(source):
    """Translate missing or outdated source pages with the shared GLM pipeline."""
    source_json = os.path.join(ROOT, 'data', 'sources', f'{source}.json')
    with open(source_json, encoding='utf-8') as f:
        data = json.load(f)

    translated = 0
    changed = False
    for article in data.get('articles', []):
        if article.get('hidden'):
            continue
        source_rel = article.get('hp', '')
        if not source_rel:
            continue
        if source == 'blog':
            zh_rel = source_rel.replace('reader.html', 'reader_zh.html')
        else:
            zh_rel = source_rel.replace('page.html', 'page_zh.html')
        source_path = os.path.join(ROOT, source_rel)
        zh_path = os.path.join(ROOT, zh_rel)
        if not os.path.isfile(source_path):
            continue
        if os.path.isfile(zh_path) and os.path.getsize(zh_path) > 200:
            # A re-fetched English page leaves its old translation behind, so a
            # missing-file check alone lets the Chinese version drift for months.
            slug = article.get('s') or os.path.basename(os.path.dirname(source_path))
            if not _translation_is_stale(source, slug, source_path, zh_path):
                continue
            log(f'  Refreshing stale translation for {source}: {article.get("s")}')

        slug = article.get('s') or os.path.basename(os.path.dirname(source_path))
        log(f'  Translating {source}: {slug}')
        cache_path = os.path.join(
            ROOT, 'data', 'translation_cache', f'{source}-{slug}.json'
        )
        title = translate_file(source_path, zh_path, cache_path, slug)
        preferred_title = article.get('tt')
        if preferred_title and preferred_title != article.get('t'):
            title = sync_translated_title(
                zh_path, preferred_title, update_heading=source == 'blog'
            ) or title
        if title and article.get('tt', article.get('t')) == article.get('t'):
            article['tt'] = title
        translated += 1
        changed = True
        log(f'    Saved: {os.path.basename(zh_path)}')

    if changed:
        with open(source_json, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    return translated


def translate_blog_articles():
    log('--- Checking for untranslated blog articles ---')
    count = _translate_source_articles('blog')
    log(f'  Blog translation complete: {count} new pages')
    return count


def translate_website_articles():
    log('--- Checking for untranslated website pages ---')
    count = _translate_source_articles('website')
    log(f'  Website translation complete: {count} new pages')
    return count


def translate_new_articles():
    """Translate new blog and website pages with the shared pipeline."""
    return {
        'blog': translate_blog_articles(),
        'website': translate_website_articles(),
    }


# === MAIN ===

def main():
    parser = argparse.ArgumentParser(description='Incremental scan for new Palantir content')
    parser.add_argument('--source', choices=['blog', 'website', 'docs', 'all'], default='all')
    parser.add_argument('--push', action='store_true', help='Auto git add, commit, push after update')
    parser.add_argument('--dry-run', action='store_true', help='Report new content without downloading')
    parser.add_argument('--no-translate', action='store_true', help='Skip translation step')
    args = parser.parse_args()

    log(f'Starting incremental scan (source={args.source}, dry_run={args.dry_run})')

    new_blog = []
    new_website = []
    if args.source in ('blog', 'all'):
        new_blog = scan_blog(dry_run=args.dry_run)
    if args.source in ('website', 'all'):
        new_website = scan_website(dry_run=args.dry_run)
    new_docs = []
    if args.source in ('docs', 'all'):
        if args.dry_run:
            new_docs = scan_docs(dry_run=True)
        else:
            updater = os.path.join(ROOT, 'tools', 'update_docs.py')
            command = [sys.executable, updater, '--workers', '3']
            if args.no_translate:
                command.append('--no-translate')
            result = subprocess.run(command, cwd=ROOT)
            if result.returncode != 0:
                log('  Docs update failed')
            else:
                try:
                    with open(os.path.join(ROOT, 'data', 'docs_update_summary.json')) as f:
                        docs_summary = json.load(f)
                    new_docs = (
                        docs_summary.get('new_slugs', [])
                        + docs_summary.get('changed_slugs', [])
                    )
                except Exception:
                    new_docs = []

    total_new = len(new_blog) + len(new_website) + len(new_docs)
    if total_new > 0 and not args.dry_run and not args.no_translate:
        translate_new_articles()

    # Rebuild both indexes after every update, not only when new pages appeared:
    # a refresh can change or retire existing pages without adding any.
    if not args.dry_run:
        log('--- Rebuilding index ---')
        subprocess.run([sys.executable, os.path.join(ROOT, 'build.py')], cwd=ROOT)
        log('--- Rebuilding search index ---')
        built = subprocess.run(
            [sys.executable, os.path.join(ROOT, 'search_index.py'), 'build'], cwd=ROOT)
        if built.returncode != 0:
            log('  Search index rebuild failed; the previous index is intact')
        checked = subprocess.run(
            [sys.executable, os.path.join(ROOT, 'search_index.py'), 'verify'], cwd=ROOT)
        if checked.returncode != 0:
            log('  Search index verification reported missing pages')

    log(f'\nScan complete. New content: {total_new} ({len(new_blog)} blog, {len(new_website)} website, {len(new_docs)} docs)')

    if not args.dry_run and total_new > 0:
        if args.push:
            log('--- Pushing to GitHub ---')
            generated = [p for p in GENERATED_PATHS if os.path.exists(os.path.join(ROOT, p))]
            subprocess.run(['git', 'add', '-A', '--', *generated], cwd=ROOT)
            has_staged = subprocess.run(['git', 'diff', '--cached', '--quiet'], cwd=ROOT).returncode == 1
            if not has_staged:
                log('  Nothing staged; skipped commit and push')
                return
            subprocess.run(['git', 'commit', '-m', f'Incremental update: {total_new} new articles ({len(new_blog)} blog, {len(new_website)} website, {len(new_docs)} docs)'], cwd=ROOT)
            result = subprocess.run(['git', 'push', 'origin', 'main'], cwd=ROOT, capture_output=True, text=True)
            if result.returncode == 0:
                log('  Pushed to GitHub successfully')
            else:
                log(f'  Push failed: {result.stderr[:100]}')
        else:
            log('To push to GitHub: git add -A && git commit -m "Add new content" && git push')
            log('Or re-run with --push to auto-push')


if __name__ == '__main__':
    # The scan writes the shared source indexes and can push; two overlapping
    # runs would interleave those writes and the commit.
    lock_path = os.path.join(ROOT, 'data', '.incremental_scan.lock')
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    with open(lock_path, 'w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log('Another incremental scan is already running; skipping this run.')
            raise SystemExit(0)
        main()
