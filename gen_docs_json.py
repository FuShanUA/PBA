#!/usr/bin/env python3
"""Generate data/sources/docs.json from content/docs/ directory."""

import json, os, re
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
CONTENT_DIR = os.path.join(ROOT, "content", "docs")
OUTPUT = os.path.join(ROOT, "data", "sources", "docs.json")
MANIFEST = os.path.join(ROOT, "data", "docs_manifest.json")


def retired_slugs():
    """Pages the upstream site no longer serves, mapped to when that was seen.

    Kept on disk and readable as archive copies, but out of the current listings.
    """
    if not os.path.isfile(MANIFEST):
        return {}
    try:
        with open(MANIFEST, encoding="utf-8") as handle:
            entries = json.load(handle).get("entries", {})
        return {slug: (entry.get("last_checked") or "")[:10]
                for slug, entry in entries.items()
                if entry.get("status") == "retired"}
    except Exception:
        return {}

def extract_h1(html):
    m = re.search(r'<h1[^>]*>(.*?)</h1>', html, re.DOTALL)
    if m:
        return re.sub(r'<[^>]+>', '', m.group(1)).strip()
    return None

def categorize(url_path):
    clean = url_path.replace("/docs/", "").strip("/")
    parts = [p for p in clean.split("/") if p]
    product = parts[0] if parts else "foundry"
    section = parts[1] if len(parts) > 1 else ""
    page = parts[-1] if parts else ""
    cat = "Documentation"
    sub_parts = [product]
    if section and section != page:
        sub_parts.append(section)
    sub = " > ".join(sub_parts)
    return cat, [sub]

def usable_zh_title(en_title, zh_title):
    """Reject a translated <h1> that is really a sentence from elsewhere on the page.

    A misaligned translation batch once wrote body text into heading nodes, and
    since the shared text cache is keyed by source text the same garbage became
    the index title of every page carrying that heading. Falling back to the
    English title keeps the listing readable if that ever happens again.
    """
    if not zh_title:
        return False
    body = zh_title.strip()
    if body.endswith(("。", "，", "、", "；")):
        return False
    if any(p in body for p in "。，、"):
        return False
    return len(body) <= max(3 * len(en_title or ""), len(en_title or "") + 20)


PRODUCT_NAMES = {"foundry": "Foundry", "apollo": "Apollo", "gotham": "Gotham"}


def humanize(segment):
    if re.fullmatch(r"[\d\-_.]+", segment):
        return segment
    return " ".join(word.capitalize()
                    for word in segment.replace("_", "-").split("-") if word)


def path_segments(article):
    """Path parts below the host, with the docs product prefix removed.

    Shared with the website and blog listings, whose URLs have other hosts.
    """
    path = re.sub(r"^https?://[^/]+", "", article.get("u", ""))
    parts = [part for part in path.strip("/").split("/") if part]
    if parts and parts[0] == "docs":
        parts = parts[1:]
    return parts


def section_qualifier(article, raw_titles, counts):
    """The section name that tells this page apart from same-heading siblings.

    Upstream headings are often just "Overview" or "Announcements", so nearly
    half the archive shares a title and listings cannot be told apart. Prefer
    the nearest ancestor whose own heading is unique; an ancestor called
    "Overview" too would only move the ambiguity up a level. With no such
    ancestor, the page's path carries the distinction.
    """
    heading = raw_titles.get(article["s"], "")
    segments = path_segments(article)
    candidates = []
    for depth in range(len(segments) - 1, 0, -1):
        label = raw_titles.get("-".join(segments[:depth]), "")
        if (label and counts.get(label, 0) == 1
                and label.casefold() != heading.casefold()):
            candidates.append(label)
    if candidates:
        # Deepest first, but a hundred-character API breadcrumb is no help in a
        # list; take the nearest ancestor that stays readable.
        short = [label for label in candidates if len(label) <= 45]
        return (short or candidates)[0]
    return path_label(article, 1)


def path_label(article, width):
    """Readable form of the last `width` path segments.

    A width covering the whole path keeps the raw spelling: upstream really
    serves both example-workflows and example_workflows, and prettifying would
    merge them again.
    """
    segments = path_segments(article)
    if not segments:
        return article["s"]
    if width >= len(segments):
        return " / ".join(segments)
    return " / ".join(humanize(part) for part in segments[-width:])


def same_words(left, right):
    """True when a qualifier would only restate the heading."""
    def key(text):
        return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (text or "").lower())
    return key(left) == key(right)


def disambiguate_titles(articles):
    """Qualify headings that more than one page shares.

    The raw heading stays in t0/tt0 so section lookup keeps using unqualified
    names and never compounds a qualifier into its own label.
    """
    for key, raw_key in (("t", "t0"), ("tt", "tt0")):
        raw_titles = {a["s"]: (a.get(key) or "").strip() for a in articles}
        counts = {}
        for title in raw_titles.values():
            counts[title] = counts.get(title, 0) + 1
        for article in articles:
            title = raw_titles[article["s"]]
            if counts.get(title, 0) < 2:
                continue
            label = section_qualifier(article, raw_titles, counts)
            if label and not same_words(label, title):
                article[raw_key] = title
                article[key] = f"{label} · {title}"
        # Widen the path one segment at a time and replace the qualifier rather
        # than appending, so titles stay short and never stack section names.
        depth = max((len(path_segments(a)) for a in articles), default=1)
        for width in range(1, depth + 1):
            groups = {}
            for article in articles:
                groups.setdefault(article.get(key), []).append(article)
            if all(len(group) < 2 for group in groups.values()):
                break
            for group in groups.values():
                if len(group) < 2:
                    continue
                for article in group:
                    heading = article.get(raw_key) or raw_titles[article["s"]]
                    label = path_label(article, width)
                    if same_words(label, heading):
                        continue
                    article[raw_key] = heading
                    article[key] = f"{label} · {heading}"


def main():
    articles = []
    retired = retired_slugs()
    for slug in sorted(os.listdir(CONTENT_DIR)):
        page_dir = os.path.join(CONTENT_DIR, slug)
        if not os.path.isdir(page_dir):
            continue
        en_path = os.path.join(page_dir, "page.html")
        zh_path = os.path.join(page_dir, "page_zh.html")
        if not os.path.exists(en_path):
            continue
        with open(en_path, "r", encoding="utf-8") as f:
            en_html = f.read()
        title = extract_h1(en_html) or slug
        zh_title = title
        if os.path.exists(zh_path):
            with open(zh_path, "r", encoding="utf-8") as f:
                zh_html = f.read()
            zh_h1 = extract_h1(zh_html)
            if usable_zh_title(title, zh_h1):
                zh_title = zh_h1
        meta_path = os.path.join(page_dir, "meta.json")
        url = ""
        url_path = ""
        if os.path.exists(meta_path):
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
            url = meta.get("url", "")
            url_path = url.replace("https://www.palantir.com", "")
        else:
            url_path = "/docs/" + slug.replace("-", "/") + "/"
            url = f"https://www.palantir.com{url_path}"
        cat, subcats = categorize(url_path)
        desc = ""
        m = re.search(r'<p[^>]*>(.*?)</p>', en_html, re.DOTALL)
        if m:
            desc = re.sub(r'<[^>]+>', '', m.group(1)).strip()[:150]
        # Only include if we have a zh translation
        has_zh = os.path.exists(zh_path) and os.path.getsize(zh_path) > 200
        article = {
            "t": title,
            "tt": zh_title if has_zh else title,
            "d": "",
            "s": slug,
            "u": url,
            "bc": [cat],
            "sc": {cat: subcats},
            "th": "",
            "ds": desc,
            "sn": desc[:150] if desc else "",
            "hp": f"content/docs/{slug}/page.html",
        }
        articles.append(article)

    for article in articles:
        if article["s"] in retired:
            article["hidden"] = True
            article["retired"] = True
            article["retired_at"] = retired[article["s"]]

    disambiguate_titles(articles)

    bc_counts = {}
    sc_counts = {}
    cat_hierarchy = {}
    for a in articles:
        for cat in a.get("bc", []):
            bc_counts[cat] = bc_counts.get(cat, 0) + 1
        for cat, subs in a.get("sc", {}).items():
            if cat not in cat_hierarchy:
                cat_hierarchy[cat] = {"subcats": []}
            for sub in subs:
                if sub and sub not in cat_hierarchy[cat]["subcats"]:
                    cat_hierarchy[cat]["subcats"].append(sub)
                key = f"{cat}::{sub}"
                sc_counts[key] = sc_counts.get(key, 0) + 1
    sc_struct = {}
    for cat, info in cat_hierarchy.items():
        sc_struct[cat] = {}
        for sub in info["subcats"]:
            key = f"{cat}::{sub}"
            sc_struct[cat][sub] = sc_counts.get(key, 0)

    output = {
        "source": "docs",
        "source_name": "Palantir Documentation",
        "source_name_zh": "Palantir 文档",
        "last_scan": datetime.now(timezone.utc).isoformat(),
        "articles": articles,
        "bc": bc_counts,
        "sc": sc_struct,
        "dt": {},
        "tag_freq": sc_counts,
        "cat_hierarchy": cat_hierarchy,
    }
    os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Generated {OUTPUT}: {len(articles)} articles")

if __name__ == "__main__":
    main()
