#!/usr/bin/env python3
"""Translate video titles and descriptions into Chinese.

Translations are cached in data/video_translations.json and written back into
data/videos.json as tt (title) and ds_zh (description). The English originals
stay in t and ds so the detail page can show both.
"""

from __future__ import annotations

import concurrent.futures
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from llm import complete, load_key  # noqa: E402

BASE = Path(__file__).resolve().parent.parent
VIDEOS = BASE / "data" / "videos.json"
CACHE = BASE / "data" / "video_translations.json"

TITLE_BATCH = 25
DESC_BATCH = 3
WORKERS = 4

TITLE_PROMPT = """下面是 Palantir 相关视频的英文标题。请把每个标题翻译成中文，要求：
1. 保留专有名词、产品名、会议名、人名、公司名的英文原文（如 Palantir、AIPCon、DevCon、Foundry、Ontology、AIP、Apollo、Gotham、Alex Karp、Shyam Sankar）；
2. 保留编号和系列信息（如 [01]、AIPCon 12、DevCon 7）；
3. 不要解释，不要添加原文没有的内容；
4. 严格按编号输出，格式：
【1】中文标题
【2】中文标题

术语约定：
- Forward Deployed Engineer → 前线部署工程师
- Forward Deployed Software Engineer → 前线部署软件工程师
- Ontology → 本体论（Ontology）
- Foundry、AIP、Apollo、Gotham、Palantir → 保留英文
- In the Spotlight → 聚焦

{items}"""

DESC_PROMPT = """下面是 Palantir 相关视频的英文简介。请把每一条完整翻译成中文，要求：
1. 逐句翻译，不要概括，不要省略；
2. 保留时间戳、链接、话题标签、专有名词、产品名、人名、公司名的原文；
3. 不要添加原文没有的内容；
4. 严格按编号输出，格式：
【1】中文简介
【2】中文简介

术语约定：
- Forward Deployed Engineer → 前线部署工程师
- Forward Deployed Software Engineer → 前线部署软件工程师
- Ontology → 本体论（Ontology）
- Foundry、AIP、Apollo、Gotham、Palantir → 保留英文

{items}"""


def numbered(items: list[str]) -> str:
    return "\n\n".join(f"【{i}】{text}" for i, text in enumerate(items, 1))


def parse_numbered(text: str, expected: int) -> list[str]:
    chunks = re.split(r"【\s*(\d+)\s*】", text)
    result: dict[int, str] = {}
    for index in range(1, len(chunks), 2):
        try:
            number = int(chunks[index])
        except ValueError:
            continue
        value = chunks[index + 1].strip() if index + 1 < len(chunks) else ""
        if value:
            result[number] = value
    return [result.get(i, "") for i in range(1, expected + 1)]


def translate_batch(key: str, prompt: str, items: list[str]) -> list[str]:
    try:
        text = complete(key, prompt.format(items=numbered(items)), max_tokens=8192)
        return parse_numbered(text, len(items))
    except Exception as error:  # noqa: BLE001 - keep other batches going
        print(f"batch failed: {error}", file=sys.stderr, flush=True)
        return [""] * len(items)


def main() -> int:
    videos = json.loads(VIDEOS.read_text(encoding="utf-8"))
    cache: dict[str, dict[str, str]] = {}
    if CACHE.exists():
        try:
            cache = json.loads(CACHE.read_text(encoding="utf-8"))
        except ValueError:
            cache = {}

    key = load_key()

    # Apply cached translations first.
    for video in videos:
        saved = cache.get(video["s"], {})
        if not video.get("tt") and saved.get("t"):
            video["tt"] = saved["t"]
        if video.get("ds") and not video.get("ds_zh") and saved.get("d"):
            video["ds_zh"] = saved["d"]

    missing_titles = [v for v in videos if not v.get("tt")]
    missing_descs = [v for v in videos if v.get("ds") and not v.get("ds_zh")]
    print(f"titles to translate: {len(missing_titles)}", file=sys.stderr, flush=True)
    print(f"descriptions to translate: {len(missing_descs)}", file=sys.stderr, flush=True)

    title_batches = [
        missing_titles[i : i + TITLE_BATCH] for i in range(0, len(missing_titles), TITLE_BATCH)
    ]
    desc_batches = [
        missing_descs[i : i + DESC_BATCH] for i in range(0, len(missing_descs), DESC_BATCH)
    ]

    def run_title_batch(batch: list[dict]) -> None:
        values = translate_batch(key, TITLE_PROMPT, [v["t"] for v in batch])
        for video, value in zip(batch, values):
            if value:
                video["tt"] = value
                cache.setdefault(video["s"], {})["t"] = value

    def run_desc_batch(batch: list[dict]) -> None:
        values = translate_batch(key, DESC_PROMPT, [v["ds"] for v in batch])
        for video, value in zip(batch, values):
            if value:
                video["ds_zh"] = value
                cache.setdefault(video["s"], {})["d"] = value

    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(run_title_batch, batch) for batch in title_batches]
        futures += [pool.submit(run_desc_batch, batch) for batch in desc_batches]
        for done, future in enumerate(concurrent.futures.as_completed(futures), 1):
            future.result()
            if done % 5 == 0 or done == len(futures):
                CACHE.write_text(
                    json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8"
                )
                print(f"{done}/{len(futures)} batches", file=sys.stderr, flush=True)

    VIDEOS.write_text(
        json.dumps(videos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        f"done: {sum(1 for v in videos if v.get('tt'))} titles, "
        f"{sum(1 for v in videos if v.get('ds_zh'))} descriptions",
        file=sys.stderr,
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
