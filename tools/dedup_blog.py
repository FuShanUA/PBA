#!/usr/bin/env python3
"""Collapse blog entries that archive the same Medium post more than once.

Medium serves one post under several URL spellings: a ﬁ ligature, or a hyphen
where the title happened to wrap. The slug-keyed scan treated each spelling as
a new post. The trailing post id is stable, so it identifies the duplicates.

Redundant directories are moved to .dedup-backup/<timestamp>/ rather than
deleted, so a wrong choice can be undone.
"""

import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from incremental_scan import medium_post_id

BLOG_JSON = os.path.join(ROOT, "data", "sources", "blog.json")
ARTICLES = os.path.join(ROOT, "articles")
BACKUP_ROOT = os.path.join(ROOT, ".dedup-backup")


def canonical_rank(article):
    """Prefer the plain-ASCII slug, then a full download, then the fuller slug."""
    slug = article.get("s", "")
    ascii_only = all(ord(ch) < 128 for ch in slug)
    has_source = os.path.isfile(os.path.join(ARTICLES, slug, "article.html"))
    return (0 if ascii_only else 1, 0 if has_source else 1, -len(slug))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    with open(BLOG_JSON, encoding="utf-8") as handle:
        data = json.load(handle)
    groups = {}
    for article in data["articles"]:
        post_id = medium_post_id(article.get("s"))
        if post_id:
            groups.setdefault(post_id, []).append(article)

    keep, drop = [], []
    for post_id, group in groups.items():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=canonical_rank)
        keep.append(ordered[0])
        drop.extend(ordered[1:])
        print(f"{post_id}: keep {ordered[0]['s']}")
        for article in ordered[1:]:
            print(f"    drop {article['s']}")
    if not drop:
        print("No duplicate posts found.")
        return
    print(f"{len(drop)} redundant entry/entries across {len(keep)} post(s)")
    if not args.apply:
        print("Dry run; pass --apply to move them aside.")
        return

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = os.path.join(BACKUP_ROOT, stamp)
    os.makedirs(backup, exist_ok=True)
    dropped_slugs = {article["s"] for article in drop}
    for slug in sorted(dropped_slugs):
        source = os.path.join(ARTICLES, slug)
        if os.path.isdir(source):
            shutil.move(source, os.path.join(backup, slug))
    data["articles"] = [a for a in data["articles"] if a.get("s") not in dropped_slugs]
    with open(BLOG_JSON, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    with open(os.path.join(backup, "removed.json"), "w", encoding="utf-8") as handle:
        json.dump(drop, handle, ensure_ascii=False, indent=2)
    print(f"Moved {len(dropped_slugs)} directory/ies to {backup}")
    print(f"Blog articles now {len(data['articles'])}")


if __name__ == "__main__":
    main()
