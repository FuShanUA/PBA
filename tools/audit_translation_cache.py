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
TRAILING_FUNCTION_WORDS = {
    "the", "a", "an", "in", "into", "from", "of", "to", "at", "on", "by", "with",
    "and", "or", "for", "as", "is", "are", "this", "that", "their", "its",
}
BATCH = 12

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


def clearly_wrong(source, target):
    """A content word cannot become a single Chinese function word.

    Large batches let the model wave these through, so they are re-judged on
    their own rather than trusted to the batch verdict.
    A fragment ending in a preposition or article legitimately translates to
    one Chinese function word, because the sentence continues past the inline
    element, so those are left to the model.
    """
    text = target.strip()
    han = re.findall(r"[\u4e00-\u9fff]", text)
    stripped = source.strip()
    words = stripped.lower().rstrip(".,:;(").split()
    if words and words[-1] in TRAILING_FUNCTION_WORDS:
        return False
    return (len(han) == 1 and text in STOPWORDS
            and (len(words) >= 2 or len(stripped) >= 6))


def title_candidates(cache):
    """Cache entries used as a page h1.

    A wrong heading is the most visible failure and is not always short enough
    for the shape filter, e.g. "Products" cached as "新建产品".
    """
    from bs4 import BeautifulSoup
    content = os.path.join(ROOT, "content", "docs")
    seen = set()
    for slug in os.listdir(content):
        path = os.path.join(content, slug, "page.html")
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            soup = BeautifulSoup(f.read(), "html.parser")
        for svg in soup.find_all("svg"):
            svg.decompose()
        heading = soup.find("h1")
        if not heading:
            continue
        text = " ".join(heading.get_text(" ", strip=True).split())
        if text and len(text.split()) <= 3 and len(text) <= 30 and text in cache:
            seen.add(text)
    return [(text, cache[text]) for text in sorted(seen)]


def link_candidates(cache):
    """Link labels whose Chinese starts with an action the English never states.

    Inline link text is translated on its own, so a label can pick up a nearby
    navigation item, e.g. "Products" cached as "新建产品".
    """
    from bs4 import BeautifulSoup
    content = os.path.join(ROOT, "content", "docs")
    labels = set()
    for slug in os.listdir(content):
        path = os.path.join(content, slug, "page.html")
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            soup = BeautifulSoup(f.read(), "html.parser")
        for anchor in soup.find_all("a"):
            text = " ".join(anchor.get_text(" ", strip=True).split())
            if text and len(text.split()) <= 3 and len(text) <= 30 and text in cache:
                labels.add(text)
    zh_action = re.compile(r"^(新建|创建|添加|编辑|选择|管理|删除|打开|配置|查看|设置|上传|下载|启用|禁用)")
    en_action = re.compile(
        r"\b(creat|add|new|edit|select|manag|delet|open|configur|view|set|upload|"
        r"download|enabl|disabl|build|install|remov|updat|chang|use|run|get|list)\w*",
        re.I)
    return [(text, cache[text]) for text in sorted(labels)
            if zh_action.match(cache[text].strip()) and not en_action.search(text)]


def ratio_candidates(cache):
    """Short sources whose Chinese is longer than the English.

    Chinese is denser, so a short label normally shrinks. A translation that
    grows past the source length has usually absorbed a neighbouring sentence,
    e.g. "You can use the" cached as "你可以利用代码库升级拉取请求中的".
    """
    def cjk(text):
        return sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return [(k, v) for k, v in sorted(cache.items())
            if isinstance(k, str) and isinstance(v, str)
            and 4 <= len(k.strip()) <= 40 and cjk(v) > len(k.strip())]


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
    unmatched = []
    for source, target in batch:
        verdict = verdicts.get(source)
        if verdict is None:
            unmatched.append((source, target))
            continue
        if verdict.get("ok"):
            continue
        fix = (verdict.get("fix") or "").strip()
        if fix and fix != target:
            results.append({"source": source, "old": target, "fix": fix})
    return results, unmatched


def invalidate_pages(sources):
    """Drop the Chinese copy and per-page cache of every page using a fixed string.

    The per-page cache is keyed by source hash and would otherwise replay the
    old translations without consulting the corrected text cache.
    """
    from bs4 import BeautifulSoup
    content = os.path.join(ROOT, "content", "docs")
    cache_dir = os.path.join(ROOT, "data", "translation_cache")
    dropped = []
    for slug in sorted(os.listdir(content)):
        en = os.path.join(content, slug, "page.html")
        zh = os.path.join(content, slug, "page_zh.html")
        if not (os.path.isfile(en) and os.path.isfile(zh)):
            continue
        with open(en, encoding="utf-8") as f:
            soup = BeautifulSoup(f.read(), "html.parser")
        texts = {" ".join(str(node).split()) for node in soup.find_all(string=True)}
        if not texts & sources:
            continue
        os.remove(zh)
        page_cache = os.path.join(cache_dir, slug + ".json")
        if os.path.isfile(page_cache):
            os.remove(page_cache)
        dropped.append(slug)
    return dropped


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="write corrections into the cache")
    parser.add_argument("--model", default="qwen-plus")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--titles", action="store_true",
                        help="audit cache entries used as page headings")
    parser.add_argument("--links", action="store_true",
                        help="audit link labels whose translation adds an action")
    parser.add_argument("--ratio", action="store_true",
                        help="audit short sources whose translation grew longer")
    parser.add_argument("--retranslate", action="store_true",
                        help="with --apply, drop affected Chinese pages so the "
                             "next translation run rebuilds them")
    parser.add_argument("--apply-report", metavar="PATH",
                        help="apply a previously written report instead of judging again")
    args = parser.parse_args()

    with open(CACHE_PATH, encoding="utf-8") as f:
        cache = json.load(f)
    if args.apply_report:
        with open(args.apply_report, encoding="utf-8") as f:
            corrections = json.load(f).get("corrections", [])
        for item in corrections:
            cache[item["source"]] = item["fix"]
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
        print(f"applied {len(corrections)} correction(s) from {args.apply_report}", flush=True)
        if args.retranslate:
            dropped = invalidate_pages({item["source"] for item in corrections})
            print(f"invalidated {len(dropped)} page(s) for re-translation", flush=True)
        return
    if args.ratio:
        candidates = ratio_candidates(cache)
    elif args.links:
        candidates = link_candidates(cache)
    elif args.titles:
        candidates = title_candidates(cache)
    else:
        candidates = suspects(cache)
    if args.limit:
        candidates = candidates[: args.limit]
    print(f"cache entries {len(cache)}; candidates {len(candidates)}", flush=True)

    key = load_key()
    corrections = []
    corrected = set()
    pending = candidates
    for attempt in range(3):
        unmatched = []
        for start in range(0, len(pending), BATCH):
            batch = pending[start:start + BATCH]
            try:
                found, missing = judge(key, batch, args.model)
                corrections.extend(found)
                corrected.update(item["source"] for item in found)
                unmatched.extend(missing)
            except Exception as exc:
                print(f"  batch {start} failed: {str(exc)[:100]}", flush=True)
                unmatched.extend(batch)
            print(f"  pass {attempt + 1}: judged {min(start + BATCH, len(pending))}/{len(pending)}; "
                  f"bad {len(corrections)}; unmatched {len(unmatched)}", flush=True)
        forced = [(s, t) for s, t in candidates
                  if clearly_wrong(s, t) and s not in corrected]
        unmatched.extend(forced)
        if not unmatched:
            pending = []
            break
        pending = unmatched
        if forced and attempt >= 1:
            # Judged alone, so a stubborn batch verdict cannot keep hiding it.
            for source, target in forced:
                try:
                    found, _ = judge(key, [(source, target)], args.model)
                    for item in found:
                        if item["source"] not in corrected:
                            corrections.append(item)
                            corrected.add(item["source"])
                except Exception:
                    pass
            pending = [p for p in pending if p[0] not in corrected]
            if not pending:
                break
    if pending:
        print(f"WARNING: {len(pending)} candidate(s) never received a verdict", flush=True)

    suffix = ("_titles" if args.titles else "_links" if args.links
              else "_ratio" if args.ratio else "")
    report_path = REPORT_PATH.replace(".json", suffix + ".json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump({"candidates": len(candidates), "corrections": corrections}, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"corrections {len(corrections)} -> {report_path}", flush=True)

    if args.apply and corrections:
        for item in corrections:
            cache[item["source"]] = item["fix"]
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
        print(f"applied {len(corrections)} correction(s) to the cache", flush=True)
        if args.retranslate:
            dropped = invalidate_pages({item["source"] for item in corrections})
            print(f"invalidated {len(dropped)} page(s) for re-translation", flush=True)


if __name__ == "__main__":
    main()
