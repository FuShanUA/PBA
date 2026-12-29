#!/usr/bin/env python3
"""Incremental Palantir patent update from Google Patents.

Discovers US publications newer than the newest record in data/patents.json,
downloads their Google Patents pages, classifies them into the archive's
category taxonomy, translates titles, and extracts full text.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import llm  # noqa: E402

PATENTS = ROOT / "data" / "patents.json"
FULLTEXT_DIR = ROOT / "content" / "patent" / "fulltext"
TRANSLATIONS = ROOT / "data" / "patent_translations.json"

GP_QUERY = "https://patents.google.com/xhr/query"
GP_PAGE = "https://patents.google.com/patent/{pn}/en"
PAGE_SIZE = 100
OVERLAP_DAYS = 30

CATEGORIES = {
    "Data Platform": ["数据库与存储", "平台架构", "工作流与编排", "用户界面",
                      "数据检索与分析", "自然语言处理", "数据处理"],
    "Security & Access": ["网络安全", "安全架构", "密码学与加密"],
    "Visualization & Imaging": ["图像处理", "图像识别"],
    "AI & Agents": ["知识表示与推理", "机器学习与智能体", "神经网络"],
    "Other": ["其他"],
}

CPC_RULES = [
    ("G06F21", "Security & Access", "安全架构"),
    ("G06Q20", "Security & Access", "密码学与加密"),
    ("H04L", "Security & Access", "网络安全"),
    ("G06N3", "AI & Agents", "神经网络"),
    ("G06N5", "AI & Agents", "知识表示与推理"),
    ("G06N", "AI & Agents", "机器学习与智能体"),
    ("G06T", "Visualization & Imaging", "图像处理"),
    ("G06V", "Visualization & Imaging", "图像识别"),
    ("G10L", "Data Platform", "自然语言处理"),
    ("G06F40", "Data Platform", "自然语言处理"),
    ("G06F16", "Data Platform", "数据检索与分析"),
    ("G06F3", "Data Platform", "用户界面"),
    ("G06F8", "Data Platform", "平台架构"),
    ("G06F9", "Data Platform", "平台架构"),
    ("G06F12", "Data Platform", "数据库与存储"),
    ("G06F", "Data Platform", "数据处理"),
    ("G06Q", "Data Platform", "数据处理"),
]


def _ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = text.replace("&nbsp;", " ").replace("&amp;", "&")
    text = text.replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"\s+", " ", text).strip()


def _fetch(url: str, *, retries: int = 3, timeout: int = 60) -> bytes:
    headers = {
        "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/131.0.0.0 Safari/537.36"),
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://patents.google.com/",
    }
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except (urllib.error.URLError, TimeoutError) as error:
            last_error = error
            time.sleep(2 * attempt)
    raise RuntimeError(f"request failed: {url}: {last_error}")


def discover(known: set[str], cutoff: str, progress) -> list[dict]:
    """Return publications after ``cutoff`` (YYYYMMDD) missing from ``known``."""
    found: list[dict] = []
    seen: set[str] = set()
    page = 0
    while True:
        query = (
            "q=palantir&assignee=Palantir Technologies&country=US"
            f"&after=publication:{cutoff}&num={PAGE_SIZE}&page={page}"
        )
        url = GP_QUERY + "?" + urllib.parse.urlencode({"url": query, "exp": ""})
        payload = json.loads(_fetch(url))
        results = payload.get("results") or {}
        cluster = (results.get("cluster") or [{}])[0]
        items = cluster.get("result") or []
        for item in items:
            patent = item.get("patent") or {}
            pn = (patent.get("publication_number") or "").upper()
            if not pn or pn in known or pn in seen:
                continue
            seen.add(pn)
            found.append({"pn": pn, "d": patent.get("publication_date") or ""})
        total_pages = results.get("total_num_pages") or 0
        page += 1
        if page >= max(total_pages, 1):
            break
        time.sleep(1.0)
    progress({"phase": "patent:discover",
              "msg": f"[{_ts()}] Google Patents 检查完成，发现 {len(found)} 件新公开"})
    return found


def parse_record(pn: str, html: str) -> dict:
    """Build a data/patents.json record from a Google Patents page."""
    title = ""
    match = re.search(r'<meta name="DC.title" content="([^"]*)"', html)
    if match:
        title = _clean(match.group(1))
    if not title:
        match = re.search(r"<title>(.*?)</title>", html, re.S)
        if match:
            parts = [p.strip() for p in _clean(match.group(1)).split(" - ")]
            if len(parts) >= 2:
                title = " - ".join(parts[1:-1] if parts[-1] == "Google Patents" else parts[1:])

    def section(name: str) -> str:
        match = re.search(rf'<section[^>]*itemprop="{name}"[^>]*>(.*?)</section>', html, re.S)
        if not match:
            return ""
        text = match.group(1)
        text = re.sub(r"<br\s*/?>", "\n", text)
        text = re.sub(r"</p>", "\n\n", text)
        text = re.sub(r"</div>", "\n", text)
        text = re.sub(r"<[^>]+>", "", text)
        text = text.replace("&nbsp;", " ").replace("&amp;", "&")
        text = text.replace("&lt;", "<").replace("&gt;", ">")
        text = re.sub(r"[ \t]+", " ", text)
        return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()

    def meta(field: str) -> str:
        match = re.search(rf'itemprop="{field}"[^>]*>(.*?)</', html, re.S)
        return _clean(match.group(1)) if match else ""

    abstract = section("abstract")
    description = section("description")
    claims = section("claims")
    # The archived records keep the abstract on one line.
    abstract = re.sub(r"\s+", " ", abstract).strip()
    inventors = [_clean(m.group(1)) for m in
                 re.finditer(r'itemprop="inventor"[^>]*>(.*?)</', html, re.S)]
    codes = re.findall(r'<span itemprop="Code">([^<]+)</span>', html)
    cpc = next((code for code in codes if "/" in code), "")
    if not cpc:
        cpc = max(codes, key=len) if codes else ""
    pdf = re.search(r'https://patentimages\.storage\.googleapis\.com/[^"\']+\.pdf', html)
    slug = pn.lower()
    return {
        "t": title,
        "tt": "",
        "d": meta("publicationDate"),
        "s": slug,
        "u": GP_PAGE.format(pn=pn),
        "bc": ["Other"],
        "sc": {"Other": ["其他"]},
        "th": "",
        "ds": abstract,
        "sn": abstract,
        "source": "patent",
        "pn": pn,
        "kind": pn[-2:],
        "inv": inventors,
        "pd": meta("priorityDate"),
        "fd": meta("filingDate"),
        "an": meta("applicationNumber"),
        "cpc": cpc,
        "dw": len(description.split()),
        "cw": len(claims.split()),
        "du": pdf.group(0) if pdf else "",
        "_description": description,
        "_claims": claims,
    }


def write_fulltext(record: dict) -> None:
    parts = []
    if record.get("_description"):
        parts.append("说明书\n\n" + record["_description"])
    if record.get("_claims"):
        parts.append("权利要求\n\n" + record["_claims"])
    if not parts:
        return
    FULLTEXT_DIR.mkdir(parents=True, exist_ok=True)
    (FULLTEXT_DIR / f"{record['s']}.txt").write_text("\n\n".join(parts), encoding="utf-8")


def _rule_classify(record: dict) -> tuple[str, str]:
    cpc = (record.get("cpc") or "").upper()
    for prefix, category, sub in CPC_RULES:
        if cpc.startswith(prefix):
            return category, sub
    return "Other", "其他"


def classify(records: list[dict], progress) -> None:
    """Fill bc/sc for new records, falling back to CPC rules per record."""
    key = llm.load_key()
    taxonomy = "\n".join(
        f"{category}: {' | '.join(subs)}" for category, subs in CATEGORIES.items()
    )
    for start in range(0, len(records), 8):
        batch = records[start:start + 8]
        lines = []
        for index, record in enumerate(batch, 1):
            abstract = re.sub(r"^Abstract\s*", "", record.get("ds") or "", flags=re.I)
            lines.append(
                f"【{index}】标题：{record.get('t', '')}\n"
                f"摘要：{abstract[:600]}\nCPC：{record.get('cpc', '')}"
            )
        prompt = (
            "下面是若干 Palantir 专利。为每一条选择一个主分类和子分类，只能从给定的分类体系中选。\n"
            "分类体系：\n" + taxonomy + "\n"
            '严格按【编号】分隔输出，每条一行 JSON：{"i":1,"bc":"主分类","sc":"子分类"}\n\n'
            + "\n\n".join(lines)
        )
        results: dict[int, tuple[str, str]] = {}
        try:
            text = llm.complete(key, prompt)
            for match in re.finditer(r'\{[^{}]*"i"\s*:\s*(\d+)[^{}]*\}', text):
                try:
                    item = json.loads(match.group(0))
                except ValueError:
                    continue
                category = str(item.get("bc", "")).strip()
                sub = str(item.get("sc", "")).strip()
                if category in CATEGORIES and sub in CATEGORIES[category]:
                    results[int(item["i"])] = (category, sub)
        except Exception as error:  # noqa: BLE001 - keep the update going
            progress({"phase": "patent:classify",
                      "msg": f"[{_ts()}] 专利分类失败，改用 CPC 规则: {error}"})
        for index, record in enumerate(batch, 1):
            category, sub = results.get(index) or _rule_classify(record)
            record["bc"] = [category]
            record["sc"] = {category: [sub]}
        progress({"phase": "patent:classify",
                  "msg": f"[{_ts()}] 已分类 {min(start + len(batch), len(records))}/{len(records)}"})


def translate_titles(records: list[dict], progress) -> None:
    """Translate new titles into data/patent_translations.json."""
    key = llm.load_key()
    translations = {}
    if TRANSLATIONS.exists():
        translations = json.loads(TRANSLATIONS.read_text(encoding="utf-8"))
    todo = [record for record in records
            if record["pn"] not in translations and record.get("t")]
    for start in range(0, len(todo), 40):
        batch = todo[start:start + 40]
        lines = "\n".join(f"{index}. {record['t']}"
                          for index, record in enumerate(batch, 1))
        prompt = (
            "把下面的专利标题翻译成中文，保持技术术语准确，"
            "只输出翻译结果，每行一条，顺序与输入一致，不要编号：\n" + lines
        )
        try:
            text = llm.complete(key, prompt)
            results = [line.strip() for line in text.splitlines() if line.strip()]
            if len(results) == len(batch):
                for record, title in zip(batch, results):
                    translations[record["pn"]] = title
            else:
                for record in batch:
                    translations.setdefault(record["pn"], record["t"])
        except Exception as error:  # noqa: BLE001 - keep the update going
            progress({"phase": "patent:translate",
                      "msg": f"[{_ts()}] 专利标题翻译失败: {error}"})
            for record in batch:
                translations.setdefault(record["pn"], record["t"])
    for record in records:
        record["tt"] = translations.get(record["pn"], "")
    TRANSLATIONS.write_text(json.dumps(translations, ensure_ascii=False, indent=1),
                            encoding="utf-8")


def _write_records(records: list[dict]) -> None:
    records.sort(key=lambda item: (item.get("d") or "", item.get("pn") or ""), reverse=True)
    payload = json.dumps(records, ensure_ascii=False, indent=1)
    tmp = PATENTS.with_suffix(".json.tmp")
    tmp.write_text(payload, encoding="utf-8")
    if PATENTS.exists():
        shutil.copy2(PATENTS, PATENTS.with_suffix(".json.bak"))
    os.replace(tmp, PATENTS)


def update(progress=None, do_translate: bool = True) -> dict:
    """Incrementally add new Palantir US publications. Returns a summary."""
    if progress is None:
        progress = lambda message: None  # noqa: E731
    records = json.loads(PATENTS.read_text(encoding="utf-8"))
    known = {(record.get("pn") or "").upper() for record in records}
    latest = max((record.get("d") or "" for record in records), default="")
    if latest:
        cutoff = (datetime.strptime(latest, "%Y-%m-%d")
                  - timedelta(days=OVERLAP_DAYS)).strftime("%Y%m%d")
    else:
        cutoff = "20000101"

    progress({"phase": "patent:discover",
              "msg": f"[{_ts()}] 检查 Google Patents 新公开（{cutoff} 之后）..."})
    try:
        found = discover(known, cutoff, progress)
    except Exception as error:  # noqa: BLE001 - report and stop this section
        progress({"phase": "patent:error",
                  "msg": f"[{_ts()}] Google Patents 检查失败: {error}"})
        return {"new": 0, "error": str(error)}
    if not found:
        progress({"phase": "patent:done", "msg": f"[{_ts()}] 专利无新公开"})
        return {"new": 0, "total": len(records)}

    progress({"phase": "patent:fetch",
              "msg": f"[{_ts()}] 下载 {len(found)} 件新公开的专利页面..."})
    new_records = []
    for index, item in enumerate(found, 1):
        try:
            html = _fetch(GP_PAGE.format(pn=item["pn"])).decode("utf-8", "replace")
            record = parse_record(item["pn"], html)
        except Exception as error:  # noqa: BLE001 - skip unreadable pages
            progress({"phase": "patent:fetch",
                      "msg": f"[{_ts()}] {item['pn']} 下载失败，跳过: {error}"})
            continue
        write_fulltext(record)
        new_records.append(record)
        progress({"phase": "patent:fetch",
                  "msg": f"[{_ts()}] 已下载 {index}/{len(found)}: {item['pn']}"})
        time.sleep(0.5)

    if new_records:
        progress({"phase": "patent:classify",
                  "msg": f"[{_ts()}] 分类 {len(new_records)} 件新专利..."})
        classify(new_records, progress)
        if do_translate:
            progress({"phase": "patent:translate",
                      "msg": f"[{_ts()}] 翻译新专利标题..."})
            translate_titles(new_records, progress)
        for record in new_records:
            record.pop("_description", None)
            record.pop("_claims", None)
        _write_records(records + new_records)
        if do_translate:
            progress({"phase": "patent:translate",
                      "msg": f"[{_ts()}] 翻译新专利摘要与通俗解释..."})
            import subprocess
            python = os.path.join(ROOT, ".venv", "bin", "python")
            if not os.path.exists(python):
                python = sys.executable
            subprocess.run([python, str(ROOT / "translate_patent_abstracts.py")],
                           cwd=ROOT, capture_output=True, text=True, timeout=3600)
            progress({"phase": "patent:translate",
                      "msg": f"[{_ts()}] 生成新专利的软件与应用场景说明..."})
            subprocess.run([python, str(ROOT / "add_patent_applications.py")],
                           cwd=ROOT, capture_output=True, text=True, timeout=3600)
            subprocess.run([python, str(ROOT / "merge_patent_applications.py")],
                           cwd=ROOT, capture_output=True, text=True, timeout=120)

    progress({"phase": "patent:done",
              "msg": f"[{_ts()}] 专利更新完成：新增 {len(new_records)} 件"})
    return {"new": len(new_records), "total": len(records) + len(new_records)}


if __name__ == "__main__":
    def _print(message: dict) -> None:
        print(message.get("msg", ""), flush=True)

    summary = update(_print)
    print(json.dumps(summary, ensure_ascii=False))
