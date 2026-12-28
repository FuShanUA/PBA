#!/usr/bin/env python3
"""Build data/videos.json from the external Palantir video library.

The library mirrors Palantir's official YouTube channel: conference series
(AIPCon, DevCon, FoundryCon, ...), official video series (People of Palantir,
Palantir Developers, ...), topic collections (Ontology, Foundry, FDE, ...) and
per-person folders. Each leaf folder is one downloaded video, usually named
"<title> [<youtube-id>]", with a sibling *.info.json (yt-dlp) carrying the
upload date, channel, duration and description.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "videos.json")
OEMBED_CACHE = os.path.join(ROOT, "data", "videos_oembed_cache.json")
DATE_CACHE = os.path.join(ROOT, "data", "videos_date_cache.json")
X_CACHE = os.path.join(ROOT, "data", "videos_x_cache.json")
# Curated cover frames for videos whose platform thumbnail is unusable
# (X videos fade in from black, so the first frame is a black card).
COVER_DIR = os.path.join(ROOT, "content", "video", "covers")
COVERS = os.path.join(ROOT, "content", "video", "covers")

LOCAL = os.path.expanduser("~/Podcast and Speech")

# Top-level folders that are not part of the Palantir archive.
SKIP_TOP = {
    "Claude Code",
    "Demis Hassabis",
    "Sequoia",
    "YC",
    "a16z",
    "Palmer Luckey",
    "videocaptionbak",
    "Mafia",
}

# Sub-folders that hold clip/transcription artifacts rather than a video.
SKIP_SUBDIRS = {"clips", "sanitized", "__pycache__"}
SUBTITLE_SUFFIXES = (".srt", ".ass", ".vtt")

# Videos that belong to a person but are not stored under that person's
# folder on the external drive. The local Gilman folder only holds subtitles,
# so the two known YouTube uploads are listed here explicitly.
KNOWN_PEOPLE_VIDEOS = [
    ("DfUm0RxXWxI", "Gilman Louie: In-Q-Tel and Funding Startups for the Government", "Gilman Louie"),
    ("_1zf-fiB884", "Gilman Louie on Palantir", "Gilman Louie"),
]

PEOPLE_MAP = {
    "Alex Karp All": "Alex Karp",
    "Shyam": "Shyam Sankar",
    "Trae Stephens": "Trae Stephens",
    "Jon Lonsdale": "Joe Lonsdale",
    "Louis Mosley": "Louis Mosley",
    "Bob McGrew": "Bob McGrew",
    "Peter Thiel": "Peter Thiel",
    "Gilman": "Gilman Louie",
}

TOPIC_MAP = {
    "Ontology": "Ontology",
    "Foundry": "Foundry",
    "FDE": "FDE",
    "Data Management": "Data Management",
}

# The AI folder is a general AI feed; keep only videos that are clearly about
# Palantir or feature Palantir executives and closely related people.
PALANTIR_RE = re.compile(
    r"palantir|alex karp|shyam sankar|trae stephens|joe lonsdale|peter thiel|"
    r"gilman louie|louis mosley|bob mcgrew|chad wahlquist|anduril|8vc",
    re.I,
)

PODCAST_RE = re.compile(
    r"podcast|no priors|all-in|a16z|srs #|shawn ryan|tbpn|bloomberg talks|"
    r"american optimist|boz to the future|mission over money|interesting times|"
    r"the state of modern war|house of data|tap the collective|god coded|"
    r"law, disrupted|law disrupted|stratechery|strictlyvc|underdog innovation|"
    r"the prologue and the promise|sacred vocation|open interest",
    re.I,
)
INTERVIEW_RE = re.compile(
    r"interview|conversation|in conversation|dialogue|fireside|q&a|chat|"
    r"talks? with|discusses|speaks with|sits down|one-on-one|"
    r"\bwith (alex karp|shyam sankar|trae stephens|joe lonsdale|louis mosley|"
    r"gilman louie|bob mcgrew|peter thiel)\b|"
    r"\b(alex karp|shyam sankar|trae stephens|joe lonsdale|louis mosley|"
    r"gilman louie|bob mcgrew|peter thiel) on\b|"
    r"^(palantir('s)? |the )?(ceo |cto |co-founder |cofounder )?"
    r"(alex karp|shyam sankar|trae stephens|joe lonsdale|louis mosley|"
    r"gilman louie|bob mcgrew|peter thiel)[^:]{0,40}:",
    re.I,
)
SPEECH_RE = re.compile(
    r"opening remarks|keynote|testimony|hearing|accepts|award|acceptance|"
    r"summit|forum|conference|bootcamp|workshop|master class|"
    r"at (the )?(reagan|baltic|sedona|warsaw|copenhagen|adipec|ceraweek|reaim)",
    re.I,
)


def clean_title(raw: str) -> str:
    title = re.sub(r"\s*\[\d{3,4}p\]\s*$", "", raw)
    title = re.sub(r"\s*\[[A-Za-z0-9_-]{11}\]\s*$", "", title)
    title = re.sub(r"\s*\[\d{15,}\]\s*$", "", title)
    title = title.replace("_", " ")
    title = re.sub(r"\s+-\s+", " | ", title)
    title = re.sub(r"\s+_+\s+", " | ", title)
    title = re.sub(r"\s{2,}", " ", title)
    title = re.sub(r"\s*[|]\s*$", "", title)
    return title.strip(" -|")


def classify(title: str, person: str = "") -> str:
    if person == "People of Palantir":
        return "访谈"
    if SPEECH_RE.search(title):
        return "演讲"
    if PODCAST_RE.search(title):
        return "播客"
    if INTERVIEW_RE.search(title):
        return "访谈"
    return "其他"


def load_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def find_file(folder: str, suffix: str) -> str | None:
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return None
    for name in names:
        if name.startswith("._") or name == "desktop.ini":
            continue
        if name.endswith(suffix):
            return os.path.join(folder, name)
    return None


def video_id_from_name(name: str) -> str | None:
    match = re.search(r"\[([A-Za-z0-9_-]{11})\]", name)
    if match:
        return match.group(1)
    # Some folders carry the id as a trailing "_<id>" token without brackets.
    match = re.search(r"_{1,2}([A-Za-z0-9_-]{11})$", name)
    if not match:
        return None
    token = match.group(1)
    # Ignore resolution-like suffixes such as "Media_1080p".
    if re.search(r"\d{3,4}p$", token):
        return None
    return token


def x_id_from_name(name: str) -> str | None:
    """X videos use a 19-digit numeric id in the folder name."""
    match = re.search(r"\[(\d{15,})\]", name)
    return match.group(1) if match else None


def video_id_from_files(folder: str) -> str | None:
    """Fall back to a video ID embedded in a subtitle or media filename."""
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    for name in names:
        if name.startswith("._") or name == "desktop.ini":
            continue
        match = re.search(
            r"\[([A-Za-z0-9_-]{11})\]|\[(\d{15,})\]|_([A-Za-z0-9_-]{11})\.", name
        )
        if match:
            token = match.group(1) or match.group(2) or match.group(3)
            if re.search(r"\d{3,4}p$", token):
                continue
            return token
    return None


def has_subtitle(folder: str) -> bool:
    """A folder counts as a video when it carries a subtitle file."""
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    for name in names:
        if name.startswith("._") or name == "desktop.ini":
            continue
        if name.lower().endswith(SUBTITLE_SUFFIXES):
            return True
    return False


def x_status_url(folder: str) -> str:
    """Recover the original tweet URL from the download workflow log."""
    log_path = os.path.join(folder, "workflow.log")
    try:
        with open(log_path, encoding="utf-8", errors="ignore") as handle:
            text = handle.read()
    except OSError:
        return ""
    match = re.search(r"https?://(?:x|twitter)\.com/[^/\s]+/status(?:es)?/\d+", text)
    return match.group(0) if match else ""


def categorize(rel_path: str) -> list[tuple[str, str]]:
    parts = rel_path.split(os.sep)
    top = parts[0]
    sub = parts[1] if len(parts) > 1 else ""

    if top == "Palantir AIPCon":
        return [("官方系列", sub or "AIPCon")]
    if top == "Palantir DevCon":
        return [("官方系列", sub or "DevCon")]
    if top == "Palantir Other Conferences":
        if sub.startswith("FoundryCon LDN 2022"):
            return [("官方系列", "FoundryCon LDN 2022")]
        if sub.startswith("FoundryCon US 2022"):
            return [("官方系列", "FoundryCon US 2022")]
        if sub.startswith("FoundryCon US 2023"):
            return [("官方系列", "FoundryCon US 2023")]
        if sub.startswith("Palantir Sovereign"):
            return [("官方系列", "Palantir Sovereign")]
        if sub.startswith("American Builder Summit"):
            return [("官方系列", "American Builder Summit")]
        if sub.startswith("Paragon 2025"):
            return [("官方系列", "Paragon 2025")]
        if sub.startswith("Prix 2024"):
            return [("官方系列", "Palantir Prix")]
        if sub.startswith("Software for Gov 2024"):
            return [("官方系列", "Software for Government Summit")]
        if sub.startswith("Palantir_ Deterministic by Design"):
            return [("官方系列", "Prodacity 2026")]
        return [("官方系列", "其他会议")]
    if top == "Palantir Official Others":
        if sub.startswith("People of Palantir"):
            return [("官方系列", "People of Palantir")]
        if sub.startswith("Palantir Developers"):
            return [("官方系列", "Palantir Developers")]
        if sub.startswith("Palantir Explained"):
            return [("官方系列", "Palantir Explained")]
        if sub.startswith("Palantir Master Classes"):
            return [("官方系列", "Palantir Master Classes")]
        if sub.startswith("Palantir Offerings"):
            return [("官方系列", "Palantir Offerings")]
        if sub.startswith("Powered by Palantir"):
            return [("官方系列", "Powered by Palantir")]
        if sub.startswith("Platforms"):
            return [("官方系列", "Platforms")]
        if sub.startswith("AIP Bootcamp"):
            return [("官方系列", "AIP Bootcamps")]
        if sub.startswith("Startup Fellowship"):
            return [("官方系列", "Startup Fellowship")]
        if sub.startswith("Decoding Palantir"):
            return [("官方系列", "Decoding Palantir")]
        if sub.startswith("Stratechery_Palantir_Interviews"):
            return [("官方系列", "Stratechery 访谈")]
        return [("官方系列", "其他官方视频")]
    if top == "Palantir Dev":
        if sub.startswith("Palantir for Builders"):
            return [("官方系列", "Palantir for Builders")]
        if sub.startswith("Getting Started with Developer Tier"):
            return [("官方系列", "Getting Started with Developer Tier")]
        if sub.startswith("Defense Solutions"):
            return [("官方系列", "Defense Solutions")]
        return [("官方系列", "Palantir Developers")]
    if top == "Palantir Earning Calls":
        return [("官方系列", "Investor Relations")]
    if top in PEOPLE_MAP:
        return [("人物", PEOPLE_MAP[top])]
    if top in TOPIC_MAP:
        return [("主题", TOPIC_MAP[top])]
    if top == "AI":
        return [("主题", "AI")]
    return []


def build_record(folder: str, rel_path: str) -> dict | None:
    name = os.path.basename(folder)
    video_id = video_id_from_name(name)
    is_x = False
    if not video_id:
        video_id = x_id_from_name(name)
        is_x = bool(video_id)
    info_path = find_file(folder, ".info.json")
    info = load_json(info_path) if info_path else {}
    if not video_id:
        video_id = info.get("id") or ""
    if not video_id:
        video_id = video_id_from_files(folder) or ""
    if not video_id:
        return None
    if re.fullmatch(r"\d{15,}", video_id):
        is_x = True

    title = info.get("title") or clean_title(name)
    date = ""
    raw_date = info.get("upload_date") or ""
    if isinstance(raw_date, str) and re.fullmatch(r"\d{8}", raw_date):
        date = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"
    elif isinstance(raw_date, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
        date = raw_date

    thumb = info.get("thumbnail") or ""
    if not thumb:
        cover = find_file(folder, "_hardsub.cover.bili.jpg") or find_file(folder, ".cover.bili.jpg")
        if cover:
            # Copy the frame into the repo: a path outside ROOT cannot be
            # served by the site (and never exists on GitHub Pages).
            os.makedirs(COVER_DIR, exist_ok=True)
            target = os.path.join(COVER_DIR, f"{video_id}.jpg")
            if not os.path.isfile(target) or os.path.getmtime(cover) > os.path.getmtime(target):
                shutil.copyfile(cover, target)
            thumb = os.path.relpath(target, ROOT)
    curated = os.path.join(COVER_DIR, f"{video_id}.jpg")
    if os.path.exists(curated):
        thumb = os.path.relpath(curated, ROOT)

    description = info.get("description") or ""
    if isinstance(description, list):
        description = " ".join(str(part) for part in description)

    duration = info.get("duration_string") or ""
    if not duration and info.get("duration"):
        seconds = int(info["duration"])
        if seconds >= 3600:
            duration = f"{seconds // 3600:d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
        else:
            duration = f"{seconds // 60:d}:{seconds % 60:02d}"

    cats = categorize(rel_path)
    if not cats:
        return None
    if re.search(r"interview series", title, re.I):
        cats.append(("官方系列", "Interview Series: CEO Alex Karp"))
    if re.search(r"technological republic", title, re.I):
        cats.append(("官方系列", "The Technological Republic"))
    if re.search(r"warp speed", title, re.I):
        cats.append(("官方系列", "Warp Speed"))
    if rel_path.startswith("AI" + os.sep) and not PALANTIR_RE.search(title):
        return None
    if re.search(r"not palantir", title, re.I):
        return None

    person = ""
    for cat, sub in cats:
        if cat == "人物":
            person = sub
            break

    bc = sorted({cat for cat, _ in cats})
    sc: dict[str, list[str]] = {}
    for cat, sub in cats:
        sc.setdefault(cat, [])
        if sub not in sc[cat]:
            sc[cat].append(sub)

    if is_x:
        url = x_status_url(folder) or f"https://x.com/i/status/{video_id}"
    else:
        url = f"https://www.youtube.com/watch?v={video_id}"
    x_status = ""
    if is_x and url:
        match = re.search(r"/status(?:es)?/(\d+)", url)
        if match:
            x_status = match.group(1)

    return {
        "s": video_id,
        "t": title,
        "tt": "",
        "d": date,
        "u": url,
        "th": thumb,
        "ds": description,
        "sn": description,
        "source": "video",
        "kind": classify(title, person),
        "person": person,
        "channel": info.get("channel") or "",
        "dur": duration,
        "bc": bc,
        "sc": sc,
        "x": is_x,
        "xs": x_status,
    }


def merge(records: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    order: list[str] = []
    for record in records:
        key = record["s"]
        if key not in merged:
            merged[key] = record
            order.append(key)
            continue
        target = merged[key]
        for field in ("t", "d", "th", "ds", "channel", "dur", "person"):
            if not target.get(field) and record.get(field):
                target[field] = record[field]
        target["bc"] = sorted(set(target.get("bc", [])) | set(record.get("bc", [])))
        for cat, subs in record.get("sc", {}).items():
            target.setdefault("sc", {}).setdefault(cat, [])
            for sub in subs:
                if sub not in target["sc"][cat]:
                    target["sc"][cat].append(sub)
        target["kind"] = classify(target.get("t", ""), target.get("person", ""))
    return [merged[key] for key in order]


def scan() -> list[dict]:
    records: list[dict] = []
    for top in sorted(os.listdir(LOCAL)):
        if top in SKIP_TOP or top.startswith("."):
            continue
        top_path = os.path.join(LOCAL, top)
        if not os.path.isdir(top_path):
            continue
        for dirpath, dirnames, filenames in os.walk(top_path):
            dirnames[:] = sorted(
                d for d in dirnames
                if not d.startswith(".") and d not in SKIP_SUBDIRS
            )
            if not has_subtitle(dirpath):
                continue
            rel_path = os.path.relpath(dirpath, LOCAL)
            record = build_record(dirpath, rel_path)
            if record:
                records.append(record)
    return merge(records)


def known_people_records() -> list[dict]:
    records = []
    for video_id, title, person in KNOWN_PEOPLE_VIDEOS:
        records.append(
            {
                "s": video_id,
                "t": title,
                "tt": "",
                "d": "",
                "u": f"https://www.youtube.com/watch?v={video_id}",
                "th": "",
                "ds": "",
                "sn": "",
                "source": "video",
                "kind": classify(title, person),
                "person": person,
                "channel": "",
                "dur": "",
                "bc": ["人物"],
                "sc": {"人物": [person]},
            }
        )
    return records


def enrich(records: list[dict], fetch_missing: bool = True) -> None:
    """Fill title/channel/thumbnail from the oEmbed cache.

    Cached values are always applied so a plain rebuild keeps its covers;
    only a cache miss triggers a network request, and only when fetch_missing
    is set (the --enrich flag).
    """
    cache = load_json(OEMBED_CACHE)
    changed = False
    for record in records:
        if record.get("x"):
            continue
        video_id = record["s"]
        cached = cache.get(video_id)
        if not cached:
            if not fetch_missing:
                continue
            url = "https://www.youtube.com/oembed?" + urllib.parse.urlencode(
                {"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"}
            )
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(request, timeout=15) as response:
                    cached = json.load(response)
            except Exception as error:  # noqa: BLE001 - keep the build going
                print(f"oEmbed failed for {video_id}: {error}", file=sys.stderr)
                cached = {}
            cache[video_id] = cached
            changed = True
            time.sleep(0.2)
        if not cached:
            continue
        if cached.get("title"):
            record["t"] = cached["title"]
        if cached.get("author_name"):
            record["channel"] = cached["author_name"]
        if cached.get("thumbnail_url"):
            record["th"] = cached["thumbnail_url"]
        record["kind"] = classify(record["t"], record.get("person", ""))
    if changed:
        with open(OEMBED_CACHE, "w", encoding="utf-8") as handle:
            json.dump(cache, handle, ensure_ascii=False, indent=2)
            handle.write("\n")


X_TITLE_ARTIFACT_RE = re.compile(r"\[\d{15,}\]|\.\.\.$|^$")


def needs_x_title(current: str) -> bool:
    """True when the stored title is a truncation artifact, not a real title."""
    return bool(X_TITLE_ARTIFACT_RE.search(current.strip()))


def x_headline(text: str) -> str:
    """First sentence of a tweet, URLs stripped, as a card headline."""
    flat = re.sub(r"https?://\S+", " ", text)
    flat = re.sub(r"\s+", " ", flat).strip()
    sentence = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", flat, maxsplit=1)[0]
    sentence = sentence.strip(" .")
    if len(sentence) > 110:
        sentence = sentence[:107].rstrip() + "..."
    return sentence


def enrich_x(records: list[dict], fetch_missing: bool = True) -> None:
    """Fill title/date/thumbnail for X videos from the fxtwitter cache."""
    cache = load_json(X_CACHE)
    changed = False
    for record in records:
        if not record.get("x"):
            continue
        video_id = record["s"]
        status_id = record.get("xs") or video_id
        cached = cache.get(video_id)
        if not cached:
            if not fetch_missing:
                continue
            url = f"https://api.fxtwitter.com/status/{status_id}"
            try:
                request = urllib.request.Request(
                    url, headers={"User-Agent": "Mozilla/5.0"}
                )
                with urllib.request.urlopen(request, timeout=20) as response:
                    cached = json.load(response)
            except Exception as error:  # noqa: BLE001 - keep the build going
                print(f"fxtwitter failed for {status_id}: {error}", file=sys.stderr)
                cached = {}
            cache[video_id] = cached
            changed = True
            time.sleep(0.2)
        tweet = (cached or {}).get("tweet") or {}
        if not tweet:
            continue
        text = tweet.get("text") or ""
        if text:
            if needs_x_title(record.get("t", "")):
                record["t"] = x_headline(text) or record.get("t", "")
        # yt-dlp only keeps the 280-char preview of long tweets; prefer the
        # full note text from fxtwitter whenever it is longer.
        if text and len(text) > len(record.get("ds") or ""):
            record["ds"] = text
            record["sn"] = text
        author = tweet.get("author") or {}
        if author.get("name") and not record.get("channel"):
            record["channel"] = author["name"]
        if not record.get("d"):
            raw = tweet.get("created_at") or ""
            try:
                record["d"] = datetime.strptime(
                    raw, "%a %b %d %H:%M:%S %z %Y"
                ).strftime("%Y-%m-%d")
            except ValueError:
                pass
        media = tweet.get("media") or {}
        videos = media.get("videos") or []
        cover = os.path.join(COVER_DIR, f"{video_id}.jpg")
        if os.path.exists(cover):
            record["th"] = os.path.relpath(cover, ROOT)
        elif videos and videos[0].get("thumbnail_url"):
            record["th"] = videos[0]["thumbnail_url"]
        if videos and videos[0].get("url"):
            record["vu"] = videos[0]["url"]
        record["kind"] = classify(record.get("t", ""), record.get("person", ""))
    if changed:
        with open(X_CACHE, "w", encoding="utf-8") as handle:
            json.dump(cache, handle, ensure_ascii=False, indent=2)
            handle.write("\n")


def fetch_dates(records: list[dict]) -> None:
    """Fill missing upload dates from the public YouTube watch page."""
    cache = load_json(DATE_CACHE)
    changed = False
    for record in records:
        if record.get("x"):
            continue
        if record.get("d"):
            continue
        video_id = record["s"]
        if video_id in cache:
            record["d"] = cache[video_id]
            continue
        url = f"https://www.youtube.com/watch?v={video_id}"
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=20) as response:
                html = response.read().decode("utf-8", "ignore")
            match = re.search(r'"uploadDate":"(\d{4}-\d{2}-\d{2})', html)
            value = match.group(1) if match else ""
        except Exception as error:  # noqa: BLE001 - keep the build going
            print(f"date fetch failed for {video_id}: {error}", file=sys.stderr)
            value = ""
        cache[video_id] = value
        changed = True
        if value:
            record["d"] = value
        time.sleep(0.2)
    if changed:
        with open(DATE_CACHE, "w", encoding="utf-8") as handle:
            json.dump(cache, handle, ensure_ascii=False, indent=2)
            handle.write("\n")


def apply_local_covers(records: list[dict]) -> None:
    """Prefer the local copy of a cover over a remote thumbnail.

    Remote thumbnails (i.ytimg.com, pbs.twimg.com) are unreachable without a
    proxy, so any cover already downloaded into the repo wins.
    """
    for record in records:
        cover = os.path.join(COVERS, f"{record['s']}.jpg")
        if os.path.isfile(cover):
            record["th"] = os.path.relpath(cover, ROOT)


def main() -> int:
    if not os.path.isdir(LOCAL):
        print(f"local video library not found: {LOCAL}", file=sys.stderr)
        return 1
    records = merge(scan() + known_people_records())
    # Keep previously translated titles/descriptions when rebuilding.
    if os.path.isfile(OUT):
        try:
            with open(OUT, encoding="utf-8") as handle:
                previous = {item.get("s"): item for item in json.load(handle)}
        except (OSError, ValueError):
            previous = {}
        for record in records:
            saved = previous.get(record["s"], {})
            if saved.get("tt"):
                record["tt"] = saved["tt"]
            if saved.get("ds_zh"):
                record["ds_zh"] = saved["ds_zh"]
            # A stored title that is not a truncation artifact was curated by
            # hand; a full rescan must not regenerate it from the folder name.
            if saved.get("t") and not needs_x_title(saved["t"]):
                record["t"] = saved["t"]
            # Clips cut from a longer programme (C-SPAN, Vimeo) carry a real
            # page URL; a rescan would otherwise regenerate a youtube.com/watch
            # link from the local file id.
            if saved.get("u") and not saved["u"].startswith(
                "https://www.youtube.com/watch?v="
            ):
                record["u"] = saved["u"]
        # Keep records that were added from official playlists and have no
        # local subtitle folder; they are still part of the archive.
        known = {record["s"] for record in records}
        for video_id, saved in previous.items():
            if video_id in known:
                continue
            if not re.fullmatch(r"[A-Za-z0-9_-]{11}|\d{15,}", video_id):
                continue
            if re.search(r"\d{3,4}p$", video_id):
                continue
            records.append(saved)
    # Cached thumbnails are applied on every build; --enrich only allows
    # network requests for videos that are not cached yet.
    enrich(records, fetch_missing="--enrich" in sys.argv)
    enrich_x(records, fetch_missing="--enrich" in sys.argv)
    if "--fetch-dates" in sys.argv:
        fetch_dates(records)
    apply_local_covers(records)
    records.sort(key=lambda item: (item.get("d") or "", item.get("t", "")), reverse=True)
    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump(records, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(f"wrote {len(records)} videos to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
