#!/usr/bin/env python3
"""Add videos from a Palantir YouTube playlist to data/videos.json.

Usage:
    python3 tools/add_playlist_videos.py <playlist-id> <series> <edition>

Example:
    python3 tools/add_playlist_videos.py PLmKm_LhXXgqT4G-OkU53d9-bAyAWAiOI1 AIPCon "AIPCon 2"
"""

from __future__ import annotations

import html
import json
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
VIDEOS = BASE / "data" / "videos.json"
YT_DLP = "/opt/homebrew/bin/yt-dlp"


def playlist_videos(playlist_id: str) -> list[tuple[str, str]]:
    result = subprocess.run(
        [YT_DLP, "--flat-playlist", "--print", "%(id)s\t%(title)s",
         f"https://www.youtube.com/playlist?list={playlist_id}"],
        capture_output=True, text=True, timeout=120,
    )
    videos = []
    for line in result.stdout.splitlines():
        if "\t" in line:
            video_id, title = line.split("\t", 1)
            videos.append((video_id.strip(), title.strip()))
    return videos


def oembed(video_id: str) -> dict:
    url = "https://www.youtube.com/oembed?" + urllib.parse.urlencode(
        {"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"}
    )
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)
    except Exception:
        return {}


def watch_page(video_id: str) -> tuple[str, str]:
    """Return (upload_date, short_description)."""
    url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=20) as response:
            page = response.read().decode("utf-8", "ignore")
    except Exception:
        return "", ""
    date_match = re.search(r'"uploadDate":"(\d{4}-\d{2}-\d{2})', page)
    desc_match = re.search(r'"shortDescription":"(.*?)","isCrawlable', page, re.S)
    description = ""
    if desc_match:
        description = desc_match.group(1).encode().decode("unicode_escape", "ignore")
        description = html.unescape(description)
    return (date_match.group(1) if date_match else ""), description


def classify(title: str) -> str:
    if re.search(r"podcast|interview|conversation|fireside|q&a", title, re.I):
        return "访谈"
    if re.search(r"opening remarks|keynote|testimony|hearing|summit|forum|conference", title, re.I):
        return "演讲"
    return "其他"


def main() -> int:
    if len(sys.argv) != 4:
        print(__doc__, file=sys.stderr)
        return 1
    playlist_id, series, edition = sys.argv[1], sys.argv[2], sys.argv[3]
    videos = json.loads(VIDEOS.read_text(encoding="utf-8"))
    existing = {item["s"] for item in videos}
    added = 0
    for video_id, title in playlist_videos(playlist_id):
        if video_id in existing:
            continue
        meta = oembed(video_id)
        date, description = watch_page(video_id)
        videos.append(
            {
                "s": video_id,
                "t": meta.get("title") or title,
                "tt": "",
                "d": date,
                "u": f"https://www.youtube.com/watch?v={video_id}",
                "th": meta.get("thumbnail_url") or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                "ds": description,
                "sn": description,
                "source": "video",
                "kind": classify(meta.get("title") or title),
                "person": "",
                "channel": meta.get("author_name") or "Palantir",
                "dur": "",
                "bc": ["官方系列"],
                "sc": {"官方系列": [series]},
                "sc3": {"官方系列": {series: [edition]}},
            }
        )
        existing.add(video_id)
        added += 1
        print(f"added {video_id}: {title}", file=sys.stderr)
        time.sleep(0.3)
    VIDEOS.write_text(
        json.dumps(videos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"added {added} videos", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
