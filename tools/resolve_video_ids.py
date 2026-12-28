#!/usr/bin/env python3
"""Resolve YouTube IDs for library folders that carry no ID in their names.

The archive scanner keys every video off an 11-character YouTube ID found in a
folder name, a media filename or an .info.json. Folders that only hold
subtitles downloaded from X/Twitter, or hand-renamed folders, have no ID at all
and were silently skipped. This script rebuilds a search query from the folder
name and the media filenames inside it, asks YouTube for the closest match and
records the result for review.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

ROOT = os.path.expanduser("~/Podcast and Speech")
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "data", "video_id_resolutions.json")
YT_DLP = "/opt/homebrew/bin/yt-dlp"

MEDIA_EXT = (".srt", ".ass", ".mp4", ".mkv", ".webm", ".m4a", ".mp3", ".vtt")
SKIP_DIR = {"clips", "sanitized", "undo", "hero_frames", ".clipcut",
            "videocaptionbak", "work-dir"}
ID_RE = re.compile(r"\[([A-Za-z0-9_-]{11})\]|_([A-Za-z0-9_-]{11})(?:\.|$)")
NOISE_RE = re.compile(
    r"\[[^\]]*\]|\([^)]*\)|【[^】]*】|_hardsub.*|\.cn&en|\.bi|\.cn|\.en|"
    r"-FasterWhisper.*|_1080p|_720p|1080p|720p|✨", re.I)


def clean(text: str) -> str:
    text = NOISE_RE.sub(" ", text)
    text = text.replace("_", " ").replace("&#039;", "'")
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip(" -_.|")


def has_id(names: list[str]) -> bool:
    return any(ID_RE.search(n) for n in names)


def best_query(folder: str, files: list[str]) -> str:
    """Prefer the longest cleaned media filename: it usually holds the real title."""
    candidates = []
    for name in files:
        stem = os.path.splitext(name)[0]
        for suffix in (".cn", ".en", ".bi", ".cn&en"):
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
        cleaned = clean(stem)
        if len(cleaned) > 12:
            candidates.append(cleaned)
    cleaned_folder = clean(folder)
    if len(cleaned_folder) > 12:
        candidates.append(cleaned_folder)
    if not candidates:
        return ""
    return max(candidates, key=len)[:110]


def tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", text.lower())}


def search(query: str) -> list[dict]:
    try:
        result = subprocess.run(
            [YT_DLP, "--flat-playlist", "--no-warnings",
             "--print", "%(id)s\t%(title)s\t%(channel)s\t%(duration)s",
             f"ytsearch3:{query}"],
            capture_output=True, text=True, timeout=60,
        )
    except Exception as error:  # noqa: BLE001
        print(f"  search failed: {error}", file=sys.stderr)
        return []
    hits = []
    for line in result.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0]:
            hits.append({"id": parts[0], "title": parts[1],
                         "channel": parts[2] if len(parts) > 2 else "",
                         "duration": parts[3] if len(parts) > 3 else ""})
    return hits


def score(query: str, title: str) -> float:
    q, t = tokens(query), tokens(title)
    if not q or not t:
        return 0.0
    return len(q & t) / len(q | t)


def main() -> int:
    resolutions: dict[str, dict] = {}
    if os.path.isfile(OUT):
        try:
            resolutions = json.load(open(OUT, encoding="utf-8"))
        except ValueError:
            resolutions = {}

    targets = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames
                       if not d.startswith(".") and d not in SKIP_DIR]
        files = [f for f in filenames
                 if not f.startswith("._") and f != "desktop.ini"]
        if not [f for f in files if f.lower().endswith(MEDIA_EXT)]:
            continue
        rel = os.path.relpath(dirpath, ROOT)
        if has_id([os.path.basename(dirpath)] + files):
            continue
        if rel in resolutions:
            continue
        targets.append((rel, os.path.basename(dirpath), files))

    print(f"folders to resolve: {len(targets)}", file=sys.stderr)
    for index, (rel, folder, files) in enumerate(targets, 1):
        query = best_query(folder, files)
        print(f"[{index}/{len(targets)}] {rel[:70]}", file=sys.stderr)
        if not query:
            resolutions[rel] = {"status": "no_query"}
            continue
        hits = search(query)
        if not hits:
            resolutions[rel] = {"status": "no_result", "query": query}
            continue
        ranked = sorted(hits, key=lambda h: score(query, h["title"]), reverse=True)
        top = ranked[0]
        confidence = score(query, top["title"])
        resolutions[rel] = {
            "status": "matched" if confidence >= 0.35 else "weak",
            "query": query,
            "id": top["id"],
            "title": top["title"],
            "channel": top["channel"],
            "duration": top["duration"],
            "confidence": round(confidence, 3),
            "alternatives": [
                {"id": h["id"], "title": h["title"], "channel": h["channel"]}
                for h in ranked[1:]
            ],
        }
        with open(OUT, "w", encoding="utf-8") as handle:
            json.dump(resolutions, handle, ensure_ascii=False, indent=2)

    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump(resolutions, handle, ensure_ascii=False, indent=2)
    matched = sum(1 for v in resolutions.values() if v.get("status") == "matched")
    weak = sum(1 for v in resolutions.values() if v.get("status") == "weak")
    none = sum(1 for v in resolutions.values()
               if v.get("status") in ("no_result", "no_query"))
    print(f"matched={matched} weak={weak} unresolved={none}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
