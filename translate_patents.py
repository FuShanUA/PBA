#!/usr/bin/env python3
"""Translate patent titles to Chinese with DashScope."""

import json
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).parent
PATENTS = BASE / "data" / "patents.json"
OUT = BASE / "data" / "patent_translations.json"
ENV = Path("/Users/shanfu/cc/.baoyu-skills/.env")
BATCH = 40


def load_key() -> str:
    for line in ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("DASHSCOPE_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("DASHSCOPE_API_KEY not found")


def translate(key: str, titles: list[str]) -> list[str]:
    lines = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(titles))
    payload = {
        "model": "qwen-plus",
        "messages": [{
            "role": "user",
            "content": (
                "把下面的专利标题翻译成中文，保持技术术语准确，"
                "只输出翻译结果，每行一条，顺序与输入一致，不要编号：\n" + lines
            ),
        }],
        "temperature": 0,
    }
    request = urllib.request.Request(
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        data = json.load(response)
    text = data["choices"][0]["message"]["content"].strip()
    return [x.strip() for x in text.split("\n") if x.strip()]


def main() -> int:
    patents = json.loads(PATENTS.read_text(encoding="utf-8"))
    translations = {}
    if OUT.exists():
        translations = json.loads(OUT.read_text(encoding="utf-8"))

    todo = [p for p in patents if p["pn"] not in translations]
    print(f"to translate: {len(todo)}", file=sys.stderr, flush=True)
    key = load_key()

    for i in range(0, len(todo), BATCH):
        batch = todo[i:i + BATCH]
        try:
            results = translate(key, [p["t"] for p in batch])
            if len(results) == len(batch):
                for patent, title in zip(batch, results):
                    translations[patent["pn"]] = title
            else:
                for patent in batch:
                    translations.setdefault(patent["pn"], patent["t"])
        except Exception as exc:
            print(f"batch {i} failed: {exc}", file=sys.stderr, flush=True)
            for patent in batch:
                translations.setdefault(patent["pn"], patent["t"])
        if (i // BATCH) % 5 == 0:
            OUT.write_text(json.dumps(translations, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"{i + len(batch)}/{len(todo)}", file=sys.stderr, flush=True)
        time.sleep(0.5)

    OUT.write_text(json.dumps(translations, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"done: {len(translations)}", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
