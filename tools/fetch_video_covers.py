#!/usr/bin/env python3
"""Download remote video thumbnails into content/video/covers/.

YouTube (i.ytimg.com) and X (pbs.twimg.com) thumbnails are unreachable
without a proxy, so the page must reference local copies. Each record's
remote `th` is stored as content/video/covers/<video-id>.jpg and the
record is rewritten to point at the local file.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIDEOS = os.path.join(ROOT, "data", "videos.json")
COVERS = os.path.join(ROOT, "content", "video", "covers")
PROXY = os.environ.get("VIDEO_COVER_PROXY", "http://127.0.0.1:7890")
WORKERS = 8


def opener():
    handler = urllib.request.ProxyHandler({"http": PROXY, "https": PROXY})
    return urllib.request.build_opener(handler)


def fetch(url: str, target: str) -> bool:
    if os.path.isfile(target) and os.path.getsize(target) > 5000:
        return True
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with opener().open(request, timeout=30) as response:
                data = response.read()
            if len(data) > 5000:
                tmp = target + ".tmp"
                with open(tmp, "wb") as handle:
                    handle.write(data)
                os.replace(tmp, target)
                return True
        except Exception as error:  # noqa: BLE001 - keep other downloads going
            if attempt == 2:
                print(f"failed {url}: {error}", file=sys.stderr)
        time.sleep(1.5 * (attempt + 1))
    return False


def main() -> int:
    with open(VIDEOS, encoding="utf-8") as handle:
        records = json.load(handle)
    os.makedirs(COVERS, exist_ok=True)

    jobs = []
    for record in records:
        th = record.get("th") or ""
        if not th.startswith(("http://", "https://")):
            continue
        video_id = record["s"]
        if not all(c.isalnum() or c in "_-" for c in video_id):
            continue
        jobs.append((video_id, th, os.path.join(COVERS, f"{video_id}.jpg")))

    print(f"remote covers to fetch: {len(jobs)}", file=sys.stderr)
    done = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(fetch, url, target): vid for vid, url, target in jobs}
        for future in as_completed(futures):
            if future.result():
                done += 1
            if done % 50 == 0:
                print(f"{done}/{len(jobs)}", file=sys.stderr, flush=True)

    local = 0
    for record in records:
        cover = os.path.join(COVERS, f"{record['s']}.jpg")
        if os.path.isfile(cover):
            record["th"] = os.path.relpath(cover, ROOT)
            local += 1

    with open(VIDEOS, "w", encoding="utf-8") as handle:
        json.dump(records, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(f"fetched {done}/{len(jobs)}, local covers: {local}/{len(records)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
