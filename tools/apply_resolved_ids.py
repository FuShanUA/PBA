#!/usr/bin/env python3
"""Add library folders whose YouTube ID had to be looked up by title.

tools/resolve_video_ids.py writes data/video_id_resolutions.json. This takes the
confident matches that fall inside the archive's Palantir scope, pulls their
metadata from YouTube, categorises them by folder path and merges them into
data/videos.json.
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from build_videos import categorize, classify  # noqa: E402

BASE = Path(__file__).resolve().parent.parent
VIDEOS = BASE / "data" / "videos.json"
RESOLUTIONS = BASE / "data" / "video_id_resolutions.json"

MIN_CONFIDENCE = 0.6

SCOPE = {
    "Alex Karp All", "Shyam", "Trae Stephens", "Jon Lonsdale", "Louis Mosley",
    "Bob McGrew", "Peter Thiel", "Gilman", "Palantir AIPCon", "Palantir DevCon",
    "Palantir Other Conferences", "Palantir Official Others", "Palantir Dev",
    "Palantir Earning Calls", "Ontology", "Foundry", "FDE",
}

# Folders whose name yields a bogus 11-character "ID" (Media_1080p) so the
# resolver skipped them; resolved by hand from the truncated title.
MANUAL = {
    "Alex Karp All/Palantir-CEO-Alex-Karp-and-Head-of-Comme_Media_1080p":
        "eTOn3-aDIIA",
}


def oembed(video_id: str) -> dict:
    url = "https://www.youtube.com/oembed?" + urllib.parse.urlencode(
        {"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"})
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)
    except Exception as error:  # noqa: BLE001
        print(f"  oembed failed {video_id}: {error}", file=sys.stderr)
        return {}


def watch_meta(video_id: str) -> tuple[str, str]:
    try:
        request = urllib.request.Request(
            f"https://www.youtube.com/watch?v={video_id}",
            headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=20) as response:
            page = response.read().decode("utf-8", "ignore")
    except Exception as error:  # noqa: BLE001
        print(f"  watch failed {video_id}: {error}", file=sys.stderr)
        return "", ""
    date = re.search(r'"uploadDate":"(\d{4}-\d{2}-\d{2})', page)
    desc = re.search(r'"shortDescription":"(.*?)","isCrawlable', page, re.S)
    text = ""
    if desc:
        text = html.unescape(desc.group(1).encode().decode("unicode_escape", "ignore"))
    return (date.group(1) if date else ""), text


def main() -> int:
    videos = json.loads(VIDEOS.read_text(encoding="utf-8"))
    existing = {v["s"] for v in videos}
    resolutions = json.loads(RESOLUTIONS.read_text(encoding="utf-8"))

    picks: dict[str, str] = {}
    for rel, info in resolutions.items():
        if info.get("status") not in ("matched", "weak"):
            continue
        if (info.get("confidence") or 0) < MIN_CONFIDENCE:
            continue
        if rel.split(os.sep)[0] not in SCOPE:
            continue
        video_id = info.get("id")
        if video_id:
            picks.setdefault(video_id, rel)
    for rel, video_id in MANUAL.items():
        picks.setdefault(video_id, rel)

    todo = {vid: rel for vid, rel in picks.items() if vid not in existing}
    print(f"candidates {len(picks)}, new {len(todo)}", file=sys.stderr)

    added = 0
    for video_id, rel in sorted(todo.items(), key=lambda kv: kv[1]):
        meta = oembed(video_id)
        date, description = watch_meta(video_id)
        title = meta.get("title") or os.path.basename(rel)
        cats = categorize(rel)
        if not cats:
            print(f"  skip (no category) {rel}", file=sys.stderr)
            continue
        person = next((sub for cat, sub in cats if cat == "人物"), "")
        bc = sorted({cat for cat, _ in cats})
        sc: dict[str, list[str]] = {}
        for cat, sub in cats:
            sc.setdefault(cat, [])
            if sub not in sc[cat]:
                sc[cat].append(sub)
        videos.append({
            "s": video_id, "t": title, "tt": "", "d": date,
            "u": f"https://www.youtube.com/watch?v={video_id}",
            "th": meta.get("thumbnail_url") or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            "ds": description, "sn": description, "source": "video",
            "kind": classify(title, person), "person": person,
            "channel": meta.get("author_name") or "", "dur": "",
            "bc": bc, "sc": sc, "sc3": {},
        })
        added += 1
        print(f"  + {video_id} {title[:60]}", file=sys.stderr)
        time.sleep(0.2)

    videos.sort(key=lambda item: (item.get("d") or "", item.get("t", "")), reverse=True)
    VIDEOS.write_text(json.dumps(videos, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print(f"added {added}, total {len(videos)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
