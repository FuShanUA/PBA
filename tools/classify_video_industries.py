#!/usr/bin/env python3
"""Classify videos into Palantir industry verticals from what is actually said.

Titles and descriptions are marketing copy: a defence keynote can mention
hospitals in one line and a hospital case talk can mention defence in passing.
So this reads the transcript, samples it across the whole runtime, and asks the
model for the verticals that carry a real share of the content. A vertical that
only comes up briefly is left out, which keeps the industry facet meaningful
while full-text search still surfaces every passing mention.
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
CACHE = BASE / "data" / "video_industries.json"
SUBTITLE_INDEX = Path("/tmp/viddiff/subtitle_index.json")

BATCH = 5
WORKERS = 4
SAMPLE_CHARS = 4200
CHUNKS = 6

INDUSTRIES = [
    "国防与情报",
    "医疗与生命科学",
    "能源与公用事业",
    "制造与工业",
    "金融与保险",
    "政府与公共部门",
    "航空与航天",
    "汽车与出行",
    "零售与消费",
    "电信与媒体",
    "建筑与工程",
    "物流与供应链",
]

PROMPT = """你在为 Palantir 视频归档做行业分类。下面每条给出标题、目录、简介，以及从字幕里均匀采样的正文片段。

请判断这个视频整体上是否属于 Palantir 在某个垂直行业的案例宣讲、客户访谈、客户成果展示，或面向该行业的产品内容。
判断依据是字幕正文里真正花了篇幅讲的内容，不是偶然提到一次的行业词。
某个行业只有在内容里占有实质比重（大致超过一成篇幅）时才输出；只是顺带提到就不要选。

可选行业（只能从下面选，可多选，也可不选）：
{industries}

一律输出「无」的情况：
- 泛泛的 AI、地缘政治、投资、创业话题，没有落到某个行业的 Palantir 落地场景
- 财报电话会、公司内部文化、招聘、员工故事、开发者教程、产品通用演示
- 行业只是被提到，但视频主题是别的东西

严格按编号输出，每行一个，格式：
【1】行业A、行业B
【2】无
只输出编号和行业名，不要输出任何解释、依据或额外文字。

{items}"""

TIMING_RE = re.compile(r"^\d{1,2}:\d{2}:\d{2}[.,]\d{1,3}\s*-->.*$")
TAG_RE = re.compile(r"<[^>]+>|\{[^}]*\}")


def transcript_text(path: str) -> str:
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
    return " ".join(lines)


def sample(text: str) -> str:
    """Take evenly spaced slices so a late-topic shift is not missed."""
    text = re.sub(r"\s{2,}", " ", text).strip()
    if not text:
        return ""
    if len(text) <= SAMPLE_CHARS:
        return text
    step = len(text) // CHUNKS
    size = SAMPLE_CHARS // CHUNKS
    return " … ".join(text[i * step : i * step + size] for i in range(CHUNKS))


def numbered(items: list[tuple[dict, str]]) -> str:
    blocks = []
    for index, (video, excerpt) in enumerate(items, 1):
        title = video.get("t") or ""
        desc = (video.get("ds") or "").replace("\n", " ")[:300]
        series = "、".join(video.get("sc", {}).get("官方系列", []))
        person = video.get("person") or ""
        blocks.append(
            f"【{index}】\n标题：{title}\n目录：{series}\n人物：{person}\n"
            f"简介：{desc}\n字幕采样：{excerpt or '（无字幕）'}"
        )
    return "\n\n".join(blocks)


def parse(text: str, expected: int) -> list[list[str]]:
    chunks = re.split(r"【\s*(\d+)\s*】", text)
    result: dict[int, list[str]] = {}
    for index in range(1, len(chunks), 2):
        try:
            number = int(chunks[index])
        except ValueError:
            continue
        if number in result:
            continue
        body = chunks[index + 1].strip() if index + 1 < len(chunks) else ""
        line = body.splitlines()[0].strip() if body else ""
        if not line or line.startswith("无"):
            result[number] = []
            continue
        parts = [p.strip() for p in re.split(r"[、,，/|]", line) if p.strip()]
        result[number] = [p for p in parts if p in INDUSTRIES]
    return [result.get(i, []) for i in range(1, expected + 1)]


def run_batch(key: str, batch: list[tuple[dict, str]]) -> tuple[list[dict], list[list[str]]]:
    prompt = PROMPT.format(industries="、".join(INDUSTRIES), items=numbered(batch))
    try:
        labels = parse(complete(key, prompt, max_tokens=4096), len(batch))
        return [video for video, _ in batch], labels
    except Exception as error:  # noqa: BLE001
        print(f"batch failed: {error}", file=sys.stderr, flush=True)
        return [video for video, _ in batch], [[] for _ in batch]


def main() -> int:
    videos = json.loads(VIDEOS.read_text(encoding="utf-8"))
    cache: dict[str, list[str]] = {}
    if CACHE.exists():
        try:
            cache = json.loads(CACHE.read_text(encoding="utf-8"))
        except ValueError:
            cache = {}

    subtitles: dict[str, str] = {}
    if SUBTITLE_INDEX.exists():
        try:
            subtitles = json.loads(SUBTITLE_INDEX.read_text(encoding="utf-8"))
        except ValueError:
            subtitles = {}

    todo = [v for v in videos if v["s"] not in cache]
    print(f"to classify: {len(todo)}", file=sys.stderr, flush=True)
    if todo:
        key = load_key()
        prepared = []
        for video in todo:
            path = subtitles.get(video["s"])
            prepared.append((video, sample(transcript_text(path)) if path else ""))
        batches = [prepared[i : i + BATCH] for i in range(0, len(prepared), BATCH)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futures = [pool.submit(run_batch, key, batch) for batch in batches]
            for done, future in enumerate(concurrent.futures.as_completed(futures), 1):
                batch, labels = future.result()
                for video, label_list in zip(batch, labels):
                    cache[video["s"]] = label_list
                if done % 5 == 0 or done == len(futures):
                    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
                    print(f"{done}/{len(futures)} batches", file=sys.stderr, flush=True)
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")

    counts: dict[str, int] = {}
    for video in videos:
        for label in cache.get(video["s"], []):
            counts[label] = counts.get(label, 0) + 1
    print(json.dumps(counts, ensure_ascii=False, indent=2), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
