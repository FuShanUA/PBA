#!/usr/bin/env python3
"""Generate software/application-scenario notes for patents.

Shardable for parallel runs: --shard K --shards N processes records where
index % N == K and writes data/patent_applications_shardK.json. After all
shards finish, run merge_patent_applications.py to fold the notes into
data/patent_abstracts.json.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import sys
import urllib.request
from pathlib import Path

BASE = Path(__file__).parent
PATENTS = BASE / "data" / "patents.json"
ABSTRACTS = BASE / "data" / "patent_abstracts.json"
ENV = Path("/Users/shanfu/cc/.baoyu-skills/.env")

PROMPT_HEAD = (
    "下面是 Palantir 公司若干专利的标题、摘要和通俗解释。请对每一条推断这项专利的技术可能关联的软件产品或应用场景，"
    "让普通读者直观理解它会用在什么软件里、用来做什么。\n"
    "要求：\n"
    "1. 若技术方向与 Palantir 已知产品对应，指出可能的产品与模块，例如 Foundry（数据集成、本体、管道、分析）、"
    "Gotham（情报与调查分析）、Apollo（软件部署与持续交付）、AIP（大模型应用平台）；"
    "措辞用“可能对应”“大致属于”等推断语气，不要断言一定用于某产品。\n"
    "2. 再给出一两个具体行业应用场景（如制造业质检、银行反洗钱、医院床位调度），说明该技术在场景里承担什么功能。\n"
    "3. 每条一到两句话，60到100字，直接给结论，不要以“这项专利”开头，不要复述摘要。\n"
    "4. 外观设计专利（摘要只描述界面外观）：说明保护的是软件界面设计本身，并推测界面可能属于哪类工具。\n"
    "5. 摘要信息不足时如实说明信息有限，只给方向性推测，不要编造具体功能。\n"
    "严格按【编号】分隔输出，格式：\n【1】\n关联场景：...\n【2】\n关联场景：...\n\n"
)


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
        abstract = re.sub(r"^Abstract\s*", "", patent.get("ds") or "", flags=re.I)[:1000]
        items.append(
            f"【{j}】\n标题：{patent.get('t', '')}\n摘要：{abstract}\n"
            f"通俗解释：{(patent.get('_expl') or '')[:200]}"
        )
    try:
        text = call(key, PROMPT_HEAD + "\n\n".join(items))
        result = {}
        chunks = re.split(r"【\d+】", text)[1:]
        for patent, chunk in zip(batch, chunks):
            match = re.search(r"关联场景[:：]\s*([\s\S]*)", chunk)
            value = (match.group(1) if match else chunk).strip()
            if value:
                result[patent["pn"]] = value
        return result
    except Exception as exc:  # noqa: BLE001 - report and retry at batch level
        print(f"batch failed: {exc}", file=sys.stderr, flush=True)
        return {}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    out = Path(args.out) if args.out else BASE / "data" / f"patent_applications_shard{args.shard}.json"
    patents = json.loads(PATENTS.read_text(encoding="utf-8"))
    abstracts = json.loads(ABSTRACTS.read_text(encoding="utf-8")) if ABSTRACTS.exists() else {}
    results = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}

    mine = [p for i, p in enumerate(patents) if i % args.shards == args.shard]
    todo = []
    for patent in mine:
        if patent["pn"] in results or abstracts.get(patent["pn"], {}).get("applications"):
            continue
        patent["_expl"] = abstracts.get(patent["pn"], {}).get("explanation", "")
        todo.append(patent)
    if args.limit:
        todo = todo[:args.limit]
    scope = todo
    print(f"shard {args.shard}/{args.shards}: to process {len(todo)}", file=sys.stderr, flush=True)

    key = load_key()
    for attempt in range(3):
        if not todo:
            break
        batches = [todo[i:i + args.batch] for i in range(0, len(todo), args.batch)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(process_batch, key, batch) for batch in batches]
            for i, future in enumerate(concurrent.futures.as_completed(futures), 1):
                results.update(future.result())
                if i % 10 == 0:
                    out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
                    print(f"{len(results)} saved", file=sys.stderr, flush=True)
        out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        todo = [p for p in todo if p["pn"] not in results]
        if todo:
            print(f"retry pass {attempt + 1}: {len(todo)} left", file=sys.stderr, flush=True)

    missing = [p["pn"] for p in scope if p["pn"] not in results]
    print(json.dumps({"shard": args.shard, "done": len(results), "missing": missing}, ensure_ascii=False), flush=True)
    return 0 if not missing else 1


if __name__ == "__main__":
    sys.exit(main())
