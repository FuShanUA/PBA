#!/usr/bin/env python3
"""Translate patent abstracts and generate plain-language explanations."""

from __future__ import annotations

import concurrent.futures
import json
import re
import sys
import urllib.request
from pathlib import Path

BASE = Path(__file__).parent
PATENTS = BASE / "data" / "patents.json"
OUT = BASE / "data" / "patent_abstracts.json"
ENV = Path("/Users/shanfu/cc/.baoyu-skills/.env")
BATCH = 5
WORKERS = 6


def load_key() -> str:
    for line in ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("DASHSCOPE_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("DASHSCOPE_API_KEY not found")


def call(key: str, prompt: str) -> str:
    payload = {
        "model": "qwen-plus",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": 8192,
    }
    request = urllib.request.Request(
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        data = json.load(response)
    return data["choices"][0]["message"]["content"].strip()


def process_batch(key: str, batch: list[dict]) -> dict:
    items = []
    for j, patent in enumerate(batch, 1):
        abstract = re.sub(r"^Abstract\s*", "", patent.get("ds") or "", flags=re.I)
        items.append(f"【{j}】\n标题：{patent.get('t', '')}\n摘要：{abstract}")
    prompt = (
        "下面是若干专利的标题和摘要。对每一条：\n"
        "1. 把摘要完整翻译成中文，逐句对应，不要概括，不要省略任何句子，绝对不要使用省略号；\n"
        "2. 用两三句通俗中文解释这项专利实际解决什么问题、用什么方法。\n"
        "严格按【编号】分隔输出，格式：\n"
        "【1】\n摘要译文：...\n通俗解释：...\n【2】\n摘要译文：...\n通俗解释：...\n\n" + "\n\n".join(items)
    )
    try:
        text = call(key, prompt)
        result = {}
        chunks = re.split(r"【\d+】", text)[1:]
        for patent, chunk in zip(batch, chunks):
            abstract_match = re.search(r"摘要译文[:：]\s*([\s\S]*?)(?=通俗解释[:：]|$)", chunk)
            explain_match = re.search(r"通俗解释[:：]\s*([\s\S]*)", chunk)
            result[patent["pn"]] = {
                "abstract_zh": (abstract_match.group(1).strip() if abstract_match else ""),
                "explanation": (explain_match.group(1).strip() if explain_match else ""),
            }
        return result
    except Exception as exc:
        print(f"batch failed: {exc}", file=sys.stderr, flush=True)
        return {}


def main() -> int:
    patents = json.loads(PATENTS.read_text(encoding="utf-8"))
    results = {}
    if OUT.exists():
        results = json.loads(OUT.read_text(encoding="utf-8"))

    todo = [p for p in patents if p["pn"] not in results]
    print(f"to process: {len(todo)}", file=sys.stderr, flush=True)
    key = load_key()
    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]

    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(process_batch, key, batch) for batch in batches]
        for i, future in enumerate(concurrent.futures.as_completed(futures), 1):
            results.update(future.result())
            if i % 10 == 0:
                OUT.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"{len(results)}/{len(patents)}", file=sys.stderr, flush=True)

    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"done: {len(results)}", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
