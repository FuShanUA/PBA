#!/usr/bin/env python3
"""Regenerate cover frames for X videos whose platform thumbnail is unusable.

X serves the first video frame as the thumbnail; videos that fade in from
black therefore get a black card in the archive. This tool locates the local
download under ~/Podcast and Speech, samples frames, and writes the most
legible early frame (usually the title card) to content/video/covers/<id>.jpg,
which build_videos.py prefers over the remote thumbnail.

Usage:
    python3 tools/make_video_covers.py            # only records with dark/missing covers
    python3 tools/make_video_covers.py --force    # regenerate every X video cover
    python3 tools/make_video_covers.py <id> [...] # specific video ids
"""

from __future__ import annotations

import argparse
import io
import json
import os
import statistics
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
VIDEOS = BASE / "data" / "videos.json"
COVER_DIR = BASE / "content" / "video" / "covers"
LOCAL = Path.home() / "Podcast and Speech"

SAMPLE_SECONDS = 30          # how far into the video to look for a title card
STEP_SECONDS = 2             # frame sampling interval within that window
DARK_MEAN = 18               # a thumbnail at or below this mean is a black card


def find_video(video_id: str) -> Path | None:
    for dirpath, dirnames, filenames in os.walk(LOCAL):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        if f"[{video_id}]" not in os.path.basename(dirpath):
            continue
        for name in filenames:
            if name.endswith(".mp4") and "hardsub" not in name:
                return Path(dirpath) / name
    return None


def frame_scores(video: Path) -> list[tuple[float, float]]:
    """Return (timestamp, contrast) for sampled frames, using ffmpeg + PIL."""
    from PIL import Image  # local import: only needed when regenerating

    scores: list[tuple[float, float]] = []
    with tempfile.TemporaryDirectory() as tmp:
        for index in range(SAMPLE_SECONDS // STEP_SECONDS):
            ts = 1.0 + index * STEP_SECONDS
            out = Path(tmp) / f"f{index}.jpg"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-ss", str(ts), "-i", str(video),
                 "-frames:v", "1", "-vf", "scale=320:-1", "-q:v", "4",
                 str(out), "-y"],
                check=True,
            )
            if not out.exists():
                continue
            pixels = Image.open(out).convert("L").tobytes()
            scores.append((ts, statistics.pstdev(pixels)))
    return scores


def pick_timestamp(scores: list[tuple[float, float]]) -> float:
    """Earliest frame whose contrast is within 10% of the best: title cards
    come first, so this prefers them over later content slides."""
    best = max(score for _, score in scores)
    for ts, score in scores:
        if score >= 0.9 * best:
            return ts
    return scores[-1][0]


def remote_is_dark(url: str) -> bool:
    if not url or not url.startswith("http"):
        return True
    from PIL import Image  # local import: only needed when regenerating

    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            data = response.read()
        pixels = Image.open(io.BytesIO(data)).convert("L").tobytes()
    except Exception:  # noqa: BLE001 - treat unreadable thumbnails as unusable
        return True
    return statistics.mean(pixels) <= DARK_MEAN


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ids", nargs="*", help="video ids to regenerate")
    parser.add_argument("--force", action="store_true",
                        help="regenerate even when the remote thumbnail looks fine")
    args = parser.parse_args()

    records = json.loads(VIDEOS.read_text(encoding="utf-8"))
    COVER_DIR.mkdir(parents=True, exist_ok=True)
    done = 0
    for record in records:
        if not record.get("x"):
            continue
        video_id = record["s"]
        if args.ids and video_id not in args.ids:
            continue
        target = COVER_DIR / f"{video_id}.jpg"
        if not args.force and not args.ids and target.exists():
            continue
        if not args.force and not args.ids and not remote_is_dark(record.get("th", "")):
            continue
        video = find_video(video_id)
        if not video:
            print(f"{video_id}: no local mp4, skipped", file=sys.stderr)
            continue
        scores = frame_scores(video)
        if not scores:
            print(f"{video_id}: no frames sampled", file=sys.stderr)
            continue
        ts = pick_timestamp(scores)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", str(ts), "-i", str(video),
             "-frames:v", "1", "-q:v", "2", str(target), "-y"],
            check=True,
        )
        print(f"{video_id}: cover from t={ts:.0f}s -> {target.relative_to(BASE)}")
        done += 1
    print(f"{done} cover(s) written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
