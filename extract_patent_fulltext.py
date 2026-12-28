#!/usr/bin/env python3
"""Extract description and claims from downloaded patent HTML into text files."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).parent
PATENTS = BASE / "data" / "patents.json"
SOURCE_HTML = Path("/Users/shanfu/Documents/ChatGPT/Tech Fix/palantir_patents/us_fulltext/html")
OUT_DIR = BASE / "content" / "patent" / "fulltext"


def clean_section(html: str, name: str) -> str:
    match = re.search(rf'<section[^>]*itemprop="{name}"[^>]*>(.*?)</section>', html, re.S)
    if not match:
        return ""
    text = match.group(1)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"</p>", "\n\n", text)
    text = re.sub(r"</div>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def main() -> int:
    patents = json.loads(PATENTS.read_text(encoding="utf-8"))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    written = 0
    skipped = 0
    for i, patent in enumerate(patents, 1):
        slug = patent.get("s")
        if not slug:
            continue
        source = SOURCE_HTML / f"{patent['pn']}.html"
        if not source.exists():
            skipped += 1
            continue
        html = source.read_text(encoding="utf-8", errors="replace")
        description = clean_section(html, "description")
        claims = clean_section(html, "claims")
        if not description and not claims:
            skipped += 1
            continue
        parts = []
        if description:
            parts.append("说明书\n\n" + description)
        if claims:
            parts.append("权利要求\n\n" + claims)
        (OUT_DIR / f"{slug}.txt").write_text("\n\n".join(parts), encoding="utf-8")
        written += 1
        if i % 300 == 0:
            print(f"{i}/{len(patents)}", file=sys.stderr, flush=True)
    print(f"written={written} skipped={skipped} -> {OUT_DIR}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
