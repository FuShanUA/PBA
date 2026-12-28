#!/usr/bin/env python3
"""Rebuild the video category tree in data/videos.json.

The tree has three levels for official series (官方系列 -> AIPCon -> AIPCon 12)
and two levels for people, topics and industries. A video can appear in several
branches at once. Data Management is removed entirely.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
VIDEOS = BASE / "data" / "videos.json"
INDUSTRIES = BASE / "data" / "video_industries.json"
# Curated category lists keyed by video id, e.g. {"<id>": [["行业", "国防"]]}.
# Keyword rules cannot see what a video is actually about (a tweet about an
# AI-generated recap carries no defense vocabulary), so curated entries win.
OVERRIDES = BASE / "data" / "video_category_overrides.json"

SERIES_SUB = {
    "AIPCon": re.compile(r"^AIPCon\s+(\d+)$", re.I),
    "DevCon": re.compile(r"^DevCon\s+(\d+)$", re.I),
    "FoundryCon": re.compile(r"^FoundryCon\b", re.I),
}

# Folder paths decide most person tags, but a video filed under a topic folder
# can still be a named executive's interview (The FDE Playbook with Bob McGrew
# lives in FDE/). Match the title only, so a passing mention in a description
# does not create a person entry.
PERSON_TITLE_RULES = [
    ("Alex Karp", re.compile(r"alex karp|\bkarp\b", re.I)),
    ("Shyam Sankar", re.compile(r"shyam sankar|\bshyam\b", re.I)),
    ("Trae Stephens", re.compile(r"trae stephens|\btrae\b", re.I)),
    ("Joe Lonsdale", re.compile(r"joe lonsdale|j\.?\s?t\.? lonsdale|\blonsdale\b", re.I)),
    ("Louis Mosley", re.compile(r"louis mosley|\bmosley\b", re.I)),
    ("Bob McGrew", re.compile(r"bob mcgrew|\bmcgrew\b", re.I)),
    ("Peter Thiel", re.compile(r"peter thiel|\bthiel\b", re.I)),
    ("Gilman Louie", re.compile(r"gilman louie|\bgilman\b", re.I)),
    ("Akshay Krishnaswamy", re.compile(r"akshay", re.I)),
    ("Ted Mabrey", re.compile(r"ted mabrey|\bmabrey\b", re.I)),
]

TOPIC_RULES = [
    ("Ontology", re.compile(r"ontology|本体", re.I)),
    ("FDE", re.compile(r"\bfde\b|forward deployed|前线部署", re.I)),
    ("Foundry", re.compile(r"foundry", re.I)),
    ("Gotham", re.compile(r"gotham", re.I)),
    ("Apollo", re.compile(r"apollo", re.I)),
]

# Industry labels come from tools/classify_video_industries.py, which reads the
# transcripts. Keyword rules used to live here and over-matched: a defence
# keynote that mentions hospitals once is not a healthcare case study.
INDUSTRY_LABELS: dict[str, list[str]] = {}
if INDUSTRIES.exists():
    try:
        INDUSTRY_LABELS = json.loads(INDUSTRIES.read_text(encoding="utf-8"))
    except ValueError:
        INDUSTRY_LABELS = {}


def add_cat(cats: list[tuple[str, str, str | None]], cat: str, sub: str, subsub: str | None = None) -> None:
    entry = (cat, sub, subsub)
    if entry not in cats:
        cats.append(entry)


def official_series(record: dict, cats: list[tuple[str, str, str | None]]) -> None:
    for value in record.get("sc", {}).get("官方系列", []):
        editions = record.get("sc3", {}).get("官方系列", {}).get(value, [])
        if editions:
            for edition in editions:
                add_cat(cats, "官方系列", value, edition)
            continue
        matched = False
        for sub, pattern in SERIES_SUB.items():
            if pattern.search(value):
                add_cat(cats, "官方系列", sub, value)
                matched = True
                break
        if not matched:
            add_cat(cats, "官方系列", value)


def people(record: dict, cats: list[tuple[str, str, str | None]]) -> None:
    for value in record.get("sc", {}).get("人物", []):
        if value.startswith("Chad"):
            continue
        add_cat(cats, "人物", value)
    title = record.get("t", "")
    for name, pattern in PERSON_TITLE_RULES:
        if pattern.search(title):
            add_cat(cats, "人物", name)


def topics(record: dict, cats: list[tuple[str, str, str | None]]) -> None:
    # The library folder structure is the authoritative topic source; keep it
    # even when the title/description carry no topic keyword, otherwise the
    # rebuild falls back to 官方系列/其他官方视频 and mislabels the video.
    for value in record.get("sc", {}).get("主题", []):
        add_cat(cats, "主题", value)
    text = " ".join([record.get("t", ""), record.get("ds", "")])
    for name, pattern in TOPIC_RULES:
        if pattern.search(text):
            add_cat(cats, "主题", name)


def industries(record: dict, cats: list[tuple[str, str, str | None]]) -> None:
    for name in INDUSTRY_LABELS.get(record.get("s", ""), []):
        add_cat(cats, "行业", name)


def rebuild(record: dict) -> bool:
    """Return False when the record should be dropped."""
    old_topics = record.get("sc", {}).get("主题", [])
    if old_topics == ["Data Management"]:
        return False

    curated = load_overrides().get(record.get("s", ""))
    if curated:
        cats = [(cat, sub, None) for cat, sub in curated]
        return apply_cats(record, cats)

    cats: list[tuple[str, str, str | None]] = []
    official_series(record, cats)
    people(record, cats)
    topics(record, cats)
    industries(record, cats)
    return apply_cats(record, cats)


def apply_cats(record: dict, cats: list[tuple[str, str, str | None]]) -> bool:

    bc = sorted({cat for cat, _, _ in cats})
    sc: dict[str, list[str]] = {}
    sc3: dict[str, dict[str, list[str]]] = {}
    for cat, sub, subsub in cats:
        sc.setdefault(cat, [])
        if sub not in sc[cat]:
            sc[cat].append(sub)
        if subsub:
            sc3.setdefault(cat, {}).setdefault(sub, [])
            if subsub not in sc3[cat][sub]:
                sc3[cat][sub].append(subsub)

    record["bc"] = bc
    record["sc"] = sc
    record["sc3"] = sc3
    if not bc:
        record["bc"] = ["官方系列"]
        record["sc"] = {"官方系列": ["其他官方视频"]}
    return True


def load_overrides() -> dict:
    if load_overrides.cache is not None:
        return load_overrides.cache
    try:
        value = json.loads(OVERRIDES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    load_overrides.cache = value if isinstance(value, dict) else {}
    return load_overrides.cache


load_overrides.cache = None


def main() -> int:
    videos = json.loads(VIDEOS.read_text(encoding="utf-8"))
    kept = []
    dropped = 0
    for record in videos:
        if rebuild(record):
            kept.append(record)
        else:
            dropped += 1
    VIDEOS.write_text(
        json.dumps(kept, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"kept {len(kept)}, dropped {dropped}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
