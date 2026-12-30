#!/usr/bin/env python3
"""Make website listing titles name the page instead of its section.

Upstream sets <title> to a section label for many pages: ten partners all called
"Partnerships", ten press releases all called "Palantir News". The page's own h1
names the subject, so it resolves those ties. It is not a blanket replacement —
"About Palantir" is a better label than its h1 "Why We're Here" — so the h1 only
wins where the title is actually shared.
"""

import argparse
import json
import os
import re
import sys
from collections import Counter

from bs4 import BeautifulSoup

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from gen_docs_json import disambiguate_titles
from tools.llm import complete, load_key

WEBSITE_JSON = os.path.join(ROOT, "data", "sources", "website.json")
TITLE_MAP = os.path.join(ROOT, "data", "website_title_zh.json")
CONTENT = os.path.join(ROOT, "content", "website")
BATCH = 30

PROMPT = """Translate these Palantir website page titles into Simplified Chinese.

Keep product names (Foundry, Gotham, Apollo, AIP, Warp Speed) and company names in
their original form. Keep it a title, not a sentence. Return ONLY a JSON array of
objects echoing the English exactly: {{"en": "<exact english>", "zh": "<chinese>"}}

Titles:
{items}
"""


def page_h1(slug):
    path = os.path.join(CONTENT, slug, "page.html")
    if not os.path.isfile(path):
        return ""
    with open(path, encoding="utf-8") as handle:
        soup = BeautifulSoup(handle.read(), "html.parser")
    heading = soup.find("h1")
    return " ".join(heading.get_text(" ", strip=True).split()) if heading else ""


def translate_titles(titles, model="qwen-plus"):
    """Return {english: chinese}; unmatched replies are left untranslated."""
    if not titles:
        return {}
    key = load_key()
    result = {}
    ordered = sorted(titles)
    for start in range(0, len(ordered), BATCH):
        batch = ordered[start:start + BATCH]
        listing = "\n".join(json.dumps(t, ensure_ascii=False) for t in batch)
        try:
            reply = complete(key, PROMPT.format(items=listing), model=model, max_tokens=4096)
            match = re.search(r"\[.*\]", reply, re.DOTALL)
            if not match:
                continue
            for item in json.loads(match.group(0)):
                source, target = item.get("en"), (item.get("zh") or "").strip()
                if isinstance(source, str) and source in titles and target:
                    result[source] = target
        except Exception as exc:
            print(f"  title batch {start} failed: {str(exc)[:90]}", flush=True)
    return result


def set_page_title(slug, name, title):
    path = os.path.join(CONTENT, slug, name)
    if not os.path.isfile(path) or not title:
        return False
    with open(path, encoding="utf-8") as handle:
        original = handle.read()
    soup = BeautifulSoup(original, "html.parser")
    if soup.title is None:
        return False
    if soup.title.get_text(strip=True) == title:
        return False
    soup.title.string = title
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(str(soup))
    return True


def promote_from_h1(articles, headings):
    """Shared titles whose own h1 names the page uniquely.

    A unique title is left alone: upstream's <title> is often the better label,
    so the h1 is a tie-breaker, not a replacement.
    """
    title_counts = Counter(a.get("t", "") for a in articles)
    heading_counts = Counter(h for h in headings.values() if h)
    promoted = []
    for article in articles:
        current = article.get("t", "")
        heading = headings.get(article["s"], "")
        if (title_counts[current] > 1 and heading and heading != current
                and heading_counts[heading] == 1):
            promoted.append((article, current, heading))
    return promoted


def repair(apply=False, quiet=False):
    with open(WEBSITE_JSON, encoding="utf-8") as handle:
        data = json.load(handle)
    articles = data.get("articles", [])
    visible = [a for a in articles
               if not a.get("hidden") and not a.get("pending")]
    headings = {a["s"]: (a.get("h1") or page_h1(a["s"])) for a in visible}
    promoted = promote_from_h1(visible, headings)
    if not quiet:
        print(f"website: {len(visible)} visible, {len(promoted)} title(s) taken from h1")

    title_map = {}
    if os.path.isfile(TITLE_MAP):
        with open(TITLE_MAP, encoding="utf-8") as handle:
            title_map = json.load(handle)

    if promoted and apply:
        for article, _old, heading in promoted:
            article["t"] = heading
            article.pop("tt", None)
        needed = {a["t"] for a in visible if not title_map.get(a["s"])}
        translations = translate_titles(needed)
        for article in visible:
            if article.get("t") in translations:
                title_map[article["s"]] = translations[article["t"]]
        with open(TITLE_MAP, "w", encoding="utf-8") as handle:
            json.dump(title_map, handle, ensure_ascii=False, indent=2)

    for article in visible:
        if title_map.get(article["s"]):
            article["tt"] = title_map[article["s"]]
        else:
            article.setdefault("tt", article.get("t", ""))

    disambiguate_titles(visible)

    pages = 0
    if apply:
        for article in visible:
            pages += set_page_title(article["s"], "page.html", article.get("t"))
            pages += set_page_title(article["s"], "page_zh.html", article.get("tt"))
        with open(WEBSITE_JSON, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)

    shared = sum(1 for count in Counter(a.get("tt") for a in visible).values() if count > 1)
    if not quiet:
        print(f"website: page <title> updated {pages}; shared Chinese titles left {shared}")
    return {"promoted": len(promoted), "titles_updated": pages, "shared": shared}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    repair(apply=args.apply)


if __name__ == "__main__":
    main()
