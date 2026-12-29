#!/usr/bin/env python3
"""Audit the shared translation cache for misaligned fragment translations.

The translator sends each text node separately, so a sentence split by inline
markup reaches the model as bare fragments ("Click the", ", or"). Misaligned
replies get cached and then reused on every page containing the same fragment.
Short candidates are selected by shape and judged by the model, because a
one-character reply is legitimate for ", or" and wrong for "Python".
"""

import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.llm import complete, load_key

CACHE_PATH = os.path.join(ROOT, "data", "translation_text_cache.json")
REPORT_PATH = os.path.join(ROOT, "data", "translation_cache_audit.json")
STOPWORDS = set("和 的 与 或 在 是 了 及 对 为 把 被 从 到 中 上 下 个 也 就 都 而 并 等".split())
BATCH = 40

PROMPT = """You audit an English-to-Chinese translation cache for technical documentation.

Each item is a text fragment taken from a docs page. Fragments are often partial
sentences because inline code and links split them, so a fragment may legitimately
translate to something very short. Judge whether the Chinese is a correct rendering
of that English fragment on its own.

Rules:
- Product names, API identifiers and library names (Python, None, PagerDuty) stay unchanged.
- Keep leading/trailing punctuation such as ", " or ". " in the Chinese equivalent.
- Mark ok=false only when the Chinese is unrelated, truncated, or a different word.
- When ok=false, give the corrected Chinese in "fix". Keep it a fragment, not a full sentence.

Return ONLY a JSON array, one object per item, echoing the English exactly so the
verdict can be matched back to it:
{{"en": "<exact english fragment>", "ok": true/false, "fix": "<chinese>"}}
Include every item, in the same order.

Items:
{items}
"""


def suspects(cache):
    out = []
    for source, target in cache.items():
        if not isinstance(source, str) or not isinstance(target, str):
            continue
        text = target.strip()
        if not text or len(source.strip()) <= 3:
            continue
        han = re.findall(r"[\u4e00-\u9fff]", text)
        if (len(han) == 1 and len(text) <= 2) or text in STOPWORDS:
            out.append((source, target))
    return out


def judge(key, batch, model):
    listing = "\n".join(f'EN: {json.dumps(s, ensure_ascii=False)}  ZH: {json.dumps(t, ensure_ascii=False)}'
                        for s, t in batch)
    reply = complete(key, PROMPT.format(items=listing), model=model, max_tokens=4096)
    match = re.search(r"\[.*\]", reply, re.DOTALL)
    if not match:
        raise RuntimeError(f"no JSON array in reply: {reply[:120]}")
    # Matching by position silently shifted fixes onto the wrong fragment when
    # the model dropped or reordered an item, so match on the echoed source.
    verdicts = {}
    for verdict in json.loads(match.group(0)):
        source = verdict.get("en")
        if isinstance(source, str):
            verdicts[source] = verdict
    results = []
    for source, target in batch:
        verdict = verdicts.get(source)
        if verdict is None:
            continue
        if verdict.get("ok"):
            continue
        fix = (verdict.get("fix") or "").strip()
        if fix and fix != target:
            results.append({"source": source, "old": target, "fix": fix})
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="write corrections into the cache")
    parser.add_argument("--model", default="qwen-plus")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    with open(CACHE_PATH, encoding="utf-8") as f:
        cache = json.load(f)
    candidates = suspects(cache)
    if args.limit:
        candidates = candidates[: args.limit]
    print(f"cache entries {len(cache)}; candidates {len(candidates)}", flush=True)

    key = load_key()
    corrections = []
    for start in range(0, len(candidates), BATCH):
        batch = candidates[start:start + BATCH]
        try:
            corrections.extend(judge(key, batch, args.model))
        except Exception as exc:
            print(f"  batch {start} failed: {str(exc)[:100]}", flush=True)
        print(f"  judged {min(start + BATCH, len(candidates))}/{len(candidates)}; bad so far {len(corrections)}", flush=True)

    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump({"candidates": len(candidates), "corrections": corrections}, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"corrections {len(corrections)} -> {REPORT_PATH}", flush=True)

    if args.apply and corrections:
        for item in corrections:
            cache[item["source"]] = item["fix"]
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
        print(f"applied {len(corrections)} correction(s) to the cache", flush=True)


if __name__ == "__main__":
    main()
