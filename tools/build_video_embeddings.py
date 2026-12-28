#!/usr/bin/env python3
"""Build semantic search vectors for the video archive.

Keyword search only matches literal tokens, so "医院怎么排班" finds nothing in a
video titled "Transforming Healthcare Staffing with Strategic Scheduling". These
vectors let the server rank by meaning instead. Each video is embedded from its
Chinese and English title, its description and a sample of the transcript, so a
topic discussed mid-episode is still retrievable.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import struct
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from llm import ENV, URL, load_key  # noqa: E402

BASE = Path(__file__).resolve().parent.parent
VIDEOS = BASE / "data" / "videos.json"
DB = BASE / "data" / "semantic.sqlite"
SUBTITLES = Path("/tmp/viddiff/subtitle_index.json")

EMBED_URL = URL.rsplit("/chat/completions", 1)[0] + "/embeddings"
MODEL = "text-embedding-v4"
DIMS = 1024
BATCH = 10
TRANSCRIPT_CHARS = 1500
CHUNKS = 5

TIMING_RE = re.compile(r"^\d{1,2}:\d{2}:\d{2}[.,]\d{1,3}\s*-->.*$")
TAG_RE = re.compile(r"<[^>]+>|\{[^}]*\}")


def transcript_sample(path: str) -> str:
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    lines = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.isdigit() or TIMING_RE.match(line):
            continue
        line = TAG_RE.sub("", line).strip()
        if line:
            lines.append(line)
    text = re.sub(r"\s{2,}", " ", " ".join(lines)).strip()
    if not text:
        return ""
    if len(text) <= TRANSCRIPT_CHARS:
        return text
    step = len(text) // CHUNKS
    size = TRANSCRIPT_CHARS // CHUNKS
    return " ".join(text[i * step : i * step + size] for i in range(CHUNKS))


def embed_text(video: dict, transcript: str) -> str:
    parts = [
        video.get("tt") or "",
        video.get("t") or "",
        (video.get("ds_zh") or "")[:400],
        (video.get("ds") or "")[:400],
        transcript,
    ]
    return "\n".join(p for p in parts if p)[:6000]


def embed_batch(key: str, texts: list[str]) -> list[list[float]]:
    payload = {"model": MODEL, "input": texts, "dimensions": DIMS,
               "encoding_format": "float"}
    for attempt in range(5):
        request = urllib.request.Request(
            EMBED_URL, data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {key}",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.load(response)
            rows = sorted(data["data"], key=lambda item: item["index"])
            return [row["embedding"] for row in rows]
        except Exception as error:  # noqa: BLE001
            wait = 4 * (attempt + 1)
            print(f"  embed retry ({error}) wait {wait}s", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError("embedding failed after retries")


def pack(vector: list[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def main() -> int:
    videos = json.loads(VIDEOS.read_text(encoding="utf-8"))
    subtitles = {}
    if SUBTITLES.exists():
        try:
            subtitles = json.loads(SUBTITLES.read_text(encoding="utf-8"))
        except ValueError:
            subtitles = {}

    conn = sqlite3.connect(DB)
    conn.execute("CREATE TABLE IF NOT EXISTS vectors ("
                 "source TEXT NOT NULL, slug TEXT NOT NULL,"
                 " text_hash TEXT NOT NULL, dim INTEGER NOT NULL,"
                 " vec BLOB NOT NULL, PRIMARY KEY (source, slug))")
    existing = {row[0]: row[1] for row in
                conn.execute("SELECT slug, text_hash FROM vectors WHERE source='video'")}

    todo = []
    for video in videos:
        text = embed_text(video, transcript_sample(subtitles.get(video["s"], "")))
        digest = hashlib.sha256(text.encode()).hexdigest()[:16]
        if existing.get(video["s"]) == digest:
            continue
        todo.append((video["s"], digest, text))
    print(f"videos {len(videos)}, to embed {len(todo)}", file=sys.stderr, flush=True)
    if not todo:
        conn.close()
        return 0

    key = load_key()
    for start in range(0, len(todo), BATCH):
        chunk = todo[start : start + BATCH]
        vectors = embed_batch(key, [item[2] for item in chunk])
        conn.executemany(
            "INSERT OR REPLACE INTO vectors (source, slug, text_hash, dim, vec)"
            " VALUES ('video', ?, ?, ?, ?)",
            [(slug, digest, DIMS, pack(vec))
             for (slug, digest, _), vec in zip(chunk, vectors)])
        conn.commit()
        print(f"{min(start + BATCH, len(todo))}/{len(todo)}", file=sys.stderr, flush=True)
        time.sleep(0.3)

    conn.close()
    print("done", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
