#!/usr/bin/env python3
"""Incremental Palantir contract update.

Merges new records from X (@PLTRs_Palantir), USAspending.gov, Palantir IR
press releases, U.S. Department of War contract announcements and SEC EDGAR
into data/contracts.json. Every source is optional: a failing source is
reported and the remaining ones still update.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import llm  # noqa: E402

CONTRACTS = ROOT / "data" / "contracts.json"
X_OUT = ROOT / "data" / "contracts_x_new.json"

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def _ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _clean(text: str) -> str:
    text = (text or "").replace("\n", " ").strip()
    text = re.sub(r"\s+", " ", text)
    return re.sub(r"https?://t\.co/\S+", "", text).strip()


def _en_title(text: str, limit: int = 110) -> str:
    title = _clean(text)
    if title.startswith("RT @"):
        title = re.sub(r"^RT @\w+: ?", "", title)
    return title[:limit]


def _http(url: str, *, data: bytes | None = None, headers: dict | None = None,
          retries: int = 3, timeout: int = 90) -> tuple[int, bytes]:
    base_headers = {"User-Agent": UA, "Accept": "application/json, text/plain, */*"}
    if headers:
        base_headers.update(headers)
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        request = urllib.request.Request(url, data=data, headers=base_headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, response.read()
        except Exception as error:  # noqa: BLE001 - retry transport errors
            last_error = error
            time.sleep(2 * attempt)
    raise RuntimeError(f"request failed: {url}: {last_error}")


def _http_json(url: str, **kwargs) -> dict:
    status, body = _http(url, **kwargs)
    if status != 200:
        raise RuntimeError(f"HTTP {status} for {url}")
    return json.loads(body)


def _hash_slug(prefix: str, *parts: str) -> str:
    digest = hashlib.md5("|".join(parts).encode()).hexdigest()[:12]
    return f"{prefix}-{digest}"


def _other_record(prefix: str, *, title: str, date: str, url: str, party: str,
                  value: str, description: str, kind: str, title_zh: str = "") -> dict:
    return {
        "s": _hash_slug(prefix, url, title, date, description[:80]),
        "t": _clean(title)[:160],
        "tt": title_zh or _clean(title)[:60],
        "d": (date or "")[:10],
        "u": url,
        "source": "contract",
        "kind": kind,
        "party": party or "",
        "value": value or "",
        "ds": _clean(description),
        "sn": title_zh or "",
        "th": None,
        "src": prefix,
        "rt": False,
        "rt_by": None,
        "metrics": {},
        "bc": [kind],
    }


# --- X (@PLTRs_Palantir) -------------------------------------------------

def fetch_x(progress, since: str) -> list[dict]:
    """Run the incremental X search and return raw tweet dicts."""
    node = shutil.which("node")
    if not node:
        progress({"phase": "contract:x",
                  "msg": f"[{_ts()}] 未找到 node，跳过 X 合同搜索"})
        return []
    script = ROOT / "tools" / "fetch_x_contracts.mjs"
    try:
        result = subprocess.run(
            [node, str(script), f"--since={since}", f"--out={X_OUT}"],
            capture_output=True, text=True, timeout=600,
        )
    except Exception as error:  # noqa: BLE001 - keep other sources going
        progress({"phase": "contract:x",
                  "msg": f"[{_ts()}] X 搜索执行失败，跳过: {error}"})
        return []
    if result.returncode != 0:
        progress({"phase": "contract:x",
                  "msg": f"[{_ts()}] X 搜索失败，跳过: "
                         f"{(result.stderr or result.stdout).strip()[:200]}"})
        return []
    payload = json.loads(X_OUT.read_text(encoding="utf-8"))
    tweets = payload.get("tweets") or []
    progress({"phase": "contract:x",
              "msg": f"[{_ts()}] X 搜索到 {len(tweets)} 条相关帖子"})
    return tweets


def _classify_x(tweets: list[dict], progress) -> dict[str, str]:
    """Label tweets A/B/C/N with one batched LLM call per 10 tweets."""
    key = llm.load_key()
    prompt_head = (
        "判断每条 X 帖子是否与「Palantir 签署或获得合同」直接相关。\n"
        "A = 宣布新的合同、任务订单(task order)、协议、中标、单一来源合同、IDIQ/BPA 订单、试点合同，或 Palantir 收到合同拨款/合同授予意向。\n"
        "B = 已有合同的进展：延期、续签、追加资金、新任务订单、合同金额更新。\n"
        "C = 讨论 Palantir 合同但不是具体签署或中标（合同争议、政策影响、竞品合同对比、背景分析、招标预告）。\n"
        "N = 与 Palantir 合同无关。\n"
        '只输出 JSON 数组，每项形如 {"i":序号,"label":"A|B|C|N"}，不要其他文字。\n\n帖子列表：\n'
    )
    labels: dict[str, str] = {}
    for start in range(0, len(tweets), 10):
        batch = tweets[start:start + 10]
        lines = "\n".join(f"{index}. {(tweet.get('text') or '')[:400]}"
                          for index, tweet in enumerate(batch, 1))
        try:
            text = llm.complete(key, prompt_head + lines)
            for match in re.finditer(r'\{[^{}]*"i"\s*:\s*(\d+)[^{}]*\}', text):
                try:
                    item = json.loads(match.group(0))
                except ValueError:
                    continue
                index = int(item["i"]) - 1
                label = str(item.get("label", "N")).strip().upper()[:1]
                if 0 <= index < len(batch) and label in ("A", "B", "C", "N"):
                    labels[batch[index]["id"]] = label
        except Exception as error:  # noqa: BLE001 - keep the update going
            progress({"phase": "contract:x",
                      "msg": f"[{_ts()}] X 帖子分类失败，相关帖子按 N 处理: {error}"})
    return labels


def _extract_x_fields(tweets: list[dict], progress) -> dict[str, dict]:
    """Extract title_zh / party / value for each tweet."""
    key = llm.load_key()
    prompt_head = (
        "从下面这条 X 帖子中提取 Palantir 合同信息，只输出 JSON：\n"
        '{"title_zh":"不超过30字的中文标题，概括合同事件",'
        '"party":"客户或机构，如 U.S. Army、NHS、ICE；没有则空字符串",'
        '"value":"合同金额，保留原文写法如 $271M、£570m；没有则空字符串"}\n\n帖子：'
    )
    fields: dict[str, dict] = {}
    for tweet in tweets:
        text = _clean(tweet.get("text"))[:700]
        try:
            raw = llm.complete(key, prompt_head + text)
            start, end = raw.find("{"), raw.rfind("}")
            parsed = json.loads(raw[start:end + 1]) if start >= 0 else {}
        except Exception:  # noqa: BLE001 - empty fields are acceptable
            parsed = {}
        fields[tweet["id"]] = {
            "title_zh": str(parsed.get("title_zh", "")).strip(),
            "party": str(parsed.get("party", "")).strip(),
            "value": str(parsed.get("value", "")).strip(),
        }
    progress({"phase": "contract:x",
              "msg": f"[{_ts()}] 已提取 {len(fields)} 条帖子的合同字段"})
    return fields


def _translate_ds(records: list[dict], progress) -> None:
    """Translate English descriptions of new records into Chinese."""
    key = llm.load_key()
    prompt_head = (
        "把下面这段英文内容翻译成中文。保留合同编号、金额、机构名、日期、产品名等"
        "原文信息，不要添加解释或评论。只输出译文。\n\n原文："
    )
    done = 0
    for record in records:
        if record.get("ds_zh") or not record.get("ds"):
            continue
        try:
            record["ds_zh"] = llm.complete(key, prompt_head + record["ds"][:1800])
        except Exception as error:  # noqa: BLE001 - keep the update going
            progress({"phase": "contract:translate",
                      "msg": f"[{_ts()}] 合同内容翻译失败: {error}"})
            break
        done += 1
        if done % 10 == 0:
            progress({"phase": "contract:translate",
                      "msg": f"[{_ts()}] 已翻译 {done} 条合同内容"})


def build_x_records(tweets: list[dict], do_translate: bool, progress,
                    known_slugs: set[str] | None = None) -> list[dict]:
    known_slugs = known_slugs or set()
    tweets = [tweet for tweet in tweets
              if "x-" + str(tweet.get("id")) not in known_slugs]
    if not tweets:
        progress({"phase": "contract:x", "msg": f"[{_ts()}] X 帖子中没有新的合同记录"})
        return []
    labels = _classify_x(tweets, progress)
    kept = [tweet for tweet in tweets
            if labels.get(tweet["id"], "N") in ("A", "B", "C")]
    if not kept:
        progress({"phase": "contract:x", "msg": f"[{_ts()}] X 帖子中没有新的合同记录"})
        return []
    fields = _extract_x_fields(kept, progress)
    records = []
    for tweet in kept:
        label = labels.get(tweet["id"], "C")
        kind = {"A": "新签", "B": "进展", "C": "相关"}[label]
        text = tweet.get("text") or ""
        try:
            date = datetime.strptime(tweet["created_at"], "%a %b %d %H:%M:%S %z %Y")
            day = date.strftime("%Y-%m-%d")
        except (KeyError, ValueError):
            day = ""
        media = tweet.get("media") or []
        thumb = next((item.get("url") for item in media
                      if item.get("type") == "photo" and item.get("url")), None)
        extracted = fields.get(tweet["id"], {})
        records.append({
            "s": "x-" + str(tweet["id"]),
            "t": _en_title(text),
            "tt": extracted.get("title_zh") or _en_title(text, 60),
            "d": day,
            "u": f"https://x.com/PLTRs_Palantir/status/{tweet['id']}",
            "source": "contract",
            "kind": kind,
            "party": extracted.get("party") or "",
            "value": extracted.get("value") or "",
            "ds": _clean(text),
            "sn": extracted.get("title_zh") or "",
            "th": thumb,
            "src": "x:PLTRs_Palantir",
            "rt": bool(tweet.get("is_retweet")),
            "rt_by": None,
            "metrics": tweet.get("metrics") or {},
            "bc": [kind],
            "ds_zh": "",
        })
    if do_translate:
        progress({"phase": "contract:translate",
                  "msg": f"[{_ts()}] 翻译 {len(records)} 条新合同内容..."})
        _translate_ds(records, progress)
    return records


# --- USAspending.gov ----------------------------------------------------

USASPENDING_SEARCH = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
USASPENDING_DETAIL = "https://api.usaspending.gov/api/v2/awards/{award_id}/"
USASPENDING_FIELDS = [
    "Award ID", "Recipient Name", "Awarding Agency", "Awarding Sub Agency",
    "Description", "Award Amount", "NAICS", "Last Modified Date",
    "generated_internal_id",
]


def _money(value) -> str:
    if value is None:
        return ""
    try:
        return f"${float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def fetch_usaspending(progress, since: str, known_urls: set[str],
                      known_piids: set[str] | None = None) -> list[dict]:
    """Fetch Palantir awards whose action date falls in the update window."""
    known_piids = known_piids or set()
    start = (datetime.strptime(since, "%Y-%m-%d") - timedelta(days=365)).strftime("%Y-%m-%d")
    end = datetime.now().strftime("%Y-%m-%d")
    awards: dict[str, dict] = {}
    for group_codes in (("A", "B", "C", "D"),
                        ("IDV_A", "IDV_B", "IDV_C", "IDV_D", "IDV_E")):
        page = 1
        while True:
            body = {
                "filters": {
                    "recipient_search_text": ["Palantir"],
                    "award_type_codes": list(group_codes),
                    "time_period": [{"start_date": start, "end_date": end}],
                },
                "fields": USASPENDING_FIELDS,
                "limit": 100,
                "page": page,
            }
            payload = _http_json(
                USASPENDING_SEARCH,
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
            )
            rows = payload.get("results") or []
            for row in rows:
                key = row.get("generated_internal_id")
                if key:
                    awards[key] = row
            if not (payload.get("page_metadata") or {}).get("hasNext"):
                break
            page += 1
            time.sleep(1.2)

    records = []
    for key, row in awards.items():
        if (row.get("Award ID") or "") in known_piids:
            continue
        time.sleep(1.2)
        try:
            detail = _http_json(USASPENDING_DETAIL.format(award_id=key))
        except Exception as error:  # noqa: BLE001 - skip unreadable awards
            progress({"phase": "contract:usaspending",
                      "msg": f"[{_ts()}] 奖项 {key} 详情获取失败，跳过: {error}"})
            continue
        pop = detail.get("period_of_performance") or {}
        awarding = detail.get("awarding_agency") or {}
        subtier = awarding.get("subtier_agency") or {}
        toptier = awarding.get("toptier_agency") or {}
        piid = detail.get("piid") or row.get("Award ID")
        description = detail.get("description") or row.get("Description") or ""
        date = (detail.get("date_signed") or pop.get("start_date")
                or (row.get("Last Modified Date") or "")[:10])
        agency = toptier.get("name") or row.get("Awarding Agency") or ""
        sub_agency = subtier.get("name") or row.get("Awarding Sub Agency") or ""
        party = " / ".join(part for part in (agency, sub_agency) if part)
        title = f"{piid} | {description[:120]}" if description else str(piid)
        url = ("https://www.usaspending.gov/award/"
               + str(detail.get("generated_unique_award_id") or key))
        if url in known_urls:
            continue
        award_type = (detail.get("type") or "").upper()
        kind = ("新签" if award_type in
                ("DEFINITIVE CONTRACT", "BPA", "INDEFINITE DELIVERY CONTRACT",
                 "PURCHASE ORDER", "DELIVERY ORDER", "TASK ORDER")
                else "进展")
        records.append(_other_record(
            "usaspending", title=title, date=date, url=url, party=party,
            value=_money(detail.get("total_obligation") or row.get("Award Amount")),
            description=description, kind=kind,
        ))
    progress({"phase": "contract:usaspending",
              "msg": f"[{_ts()}] USAspending 检查完成，新增 {len(records)} 条"})
    return records


# --- Palantir investor relations ----------------------------------------

IR_BASE = "https://investors.palantir.com"
IR_YEARS = f"{IR_BASE}/feed/PressRelease.svc/GetPressReleaseYearList?languageId=1"
IR_LIST = (f"{IR_BASE}/feed/PressRelease.svc/GetPressReleaseList"
           "?languageId=1&bodyType=1&year={year}&includeTags=true"
           "&pressReleaseDateFilter=1")
IR_TITLE_RE = re.compile(
    r"(contract|agreement|award|task order|idiq|procurement|army|navy|air force|"
    r"marine corps|space force|defense|defence|government|federal|nhs|nato|"
    r"ministry|titan|maven|ngc2|warp core|partnership|partner|collaboration|"
    r"alliance|customer|expands|expand|renewal|renews|selects|chooses|deploy|"
    r"signs|secures|wins|fedramp|irap|authorization|accreditation)", re.I)
IR_STRONG_RE = re.compile(
    r"(contract (worth|valued|value)|\$[\d,.]+ ?(contract|agreement)|"
    r"awarded (a |an )?(firm|cost|time)|task order|idiq|enterprise agreement|"
    r"statement of work|solicitation)", re.I)
IR_EXCLUDE_RE = re.compile(
    r"(reports q[1-4]|revenue growth|issues fy|guidance|earnings release|"
    r"date of .*earnings|financial results|notice of principal executive|"
    r"webcast|conference call|10-k|10-q|annual report|dresner|foundrycon|"
    r"broadcast of)", re.I)


def _html_text(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", text).strip()


def fetch_ir(progress, known_urls: set[str], do_translate: bool) -> list[dict]:
    years = _http_json(IR_YEARS).get("GetPressReleaseYearListResult") or []
    records = []
    for year in sorted(years, reverse=True)[:2]:
        items = _http_json(IR_LIST.format(year=year)).get("GetPressReleaseListResult") or []
        for item in items:
            title = (item.get("Headline") or "").strip()
            body = _html_text(item.get("Body"))
            short = _html_text(item.get("ShortBody"))
            text = f"{title} {short} {body[:1500]}"
            if IR_EXCLUDE_RE.search(title):
                continue
            title_hit = IR_TITLE_RE.search(title)
            body_hit = IR_STRONG_RE.search(text)
            if not title_hit and not body_hit:
                continue
            link = item.get("LinkToDetailPage") or ""
            url = IR_BASE + link if link.startswith("/") else link
            if not url or url in known_urls:
                continue
            raw_date = (item.get("PressReleaseDate") or "")[:10]
            date = ""
            if raw_date:
                month, day, year_part = raw_date.split("/")
                date = f"{year_part}-{month}-{day}"
            kind = "进展" if re.search(r"expand|extend|renew|expansion", title, re.I) else "新签"
            title_zh = ""
            if do_translate:
                try:
                    title_zh = llm.complete(
                        llm.load_key(),
                        "把下面这条 Palantir 新闻稿标题翻译成不超过30字的中文标题，"
                        "保留客户机构和金额（如果有）。只输出标题，不要引号。\n\n标题：" + title,
                    )
                except Exception:  # noqa: BLE001 - English title is acceptable
                    title_zh = ""
            records.append(_other_record(
                "press", title=title, date=date, url=url, party="", value="",
                description=short or body[:500], kind=kind, title_zh=title_zh,
            ))
        time.sleep(1.2)
    progress({"phase": "contract:ir",
              "msg": f"[{_ts()}] Palantir 新闻稿检查完成，新增 {len(records)} 条"})
    return records


# --- U.S. Department of War contract announcements ----------------------

DOD_SEARCH = "https://www.war.gov/News/Contracts/Search/Palantir/"
DOD_MONTHS = {"jan": "01", "feb": "02", "mar": "03", "apr": "04", "may": "05",
              "jun": "06", "jul": "07", "aug": "08", "sep": "09", "oct": "10",
              "nov": "11", "dec": "12"}


def _dod_date(text: str) -> str:
    match = re.search(r"([A-Za-z]+)\.?\s+(\d{1,2}),\s+(\d{4})", text or "")
    if not match:
        return ""
    month = DOD_MONTHS.get(match.group(1)[:3].lower())
    return f"{match.group(3)}-{month}-{int(match.group(2)):02d}" if month else ""


def _dod_entries(text: str) -> list[dict]:
    entries = []
    agency = ""
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if re.fullmatch(r"[A-Z][A-Z .&/,-]{2,60}", line) and len(line) < 60:
            agency = line
            continue
        if "palantir" in line.lower():
            entries.append({"agency": agency, "text": line})
    return entries


def fetch_dod(progress, known_urls: set[str]) -> list[dict]:
    """Scrape new contract announcements; stops at the first fully known page."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        progress({"phase": "contract:dod",
                  "msg": f"[{_ts()}] 未安装 playwright，跳过国防部合同公告"})
        return []
    records = []
    with sync_playwright() as playwright:
        # Akamai blocks the bundled headless Chromium; the installed Chrome
        # passes, so prefer it and fall back to the bundled browser.
        try:
            browser = playwright.chromium.launch(headless=True, channel="chrome")
        except Exception:  # noqa: BLE001 - Chrome may not be installed
            browser = playwright.chromium.launch(headless=True)
        page = browser.new_context(
            user_agent=UA, locale="en-US",
            viewport={"width": 1280, "height": 900},
        ).new_page()
        articles: dict[str, str] = {}
        for page_no in range(1, 21):
            url = DOD_SEARCH if page_no == 1 else f"{DOD_SEARCH}?Page={page_no}"
            response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
            if not response or response.status != 200:
                if page_no == 1:
                    progress({"phase": "contract:dod",
                              "msg": f"[{_ts()}] 国防部合同公告访问失败"
                                     f"（HTTP {response.status if response else '?'}），跳过"})
                break
            page.wait_for_timeout(2500)
            items = page.evaluate(
                """() => [...document.querySelectorAll("a")]
                    .filter((a) => /Contracts For/i.test(a.textContent || ""))
                    .map((a) => ({title: (a.textContent || "").trim()
                        .replace(/\\s+/g, " "), url: a.href}))"""
            )
            fresh = [item for item in items if item["url"] not in known_urls]
            for item in items:
                articles.setdefault(item["url"], item["title"])
            if not fresh:
                break
            time.sleep(1.5)

        for url, title in articles.items():
            if url in known_urls:
                continue
            response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
            if not response or response.status != 200:
                continue
            page.wait_for_timeout(1800)
            text = page.evaluate("() => document.body.innerText")
            date = _dod_date(text)
            for entry in _dod_entries(text):
                amount = re.search(r"\$[\d,]+(?:\.\d{2})?", entry["text"])
                records.append(_other_record(
                    "dod", title=f"{title} - Palantir", date=date, url=url,
                    party=entry["agency"], value=amount.group(0) if amount else "",
                    description=entry["text"], kind="新签",
                ))
            time.sleep(1.5)
        browser.close()
    progress({"phase": "contract:dod",
              "msg": f"[{_ts()}] 国防部合同公告检查完成，新增 {len(records)} 条"})
    return records


# --- SEC EDGAR -----------------------------------------------------------

SEC_CIK = "0001321655"
SEC_SUBMISSIONS = f"https://data.sec.gov/submissions/CIK{SEC_CIK}.json"
SEC_ARCHIVE = f"https://www.sec.gov/Archives/edgar/data/{int(SEC_CIK)}"
SEC_HEADERS = {
    "User-Agent": "PalantirContractsResearch/1.0 (contract research; contact: research@example.org)",
}
SEC_KEYWORDS = [
    "backlog", "customer concentration", "customer i represented",
    "no customer represented", "accounts receivable", "revenue by customer",
    "concentration of", "remaining performance obligation", "government contract",
    "contract asset", "contract liability", "material contract", "major contract",
    "contract with", "contracts with", "task order", "idiq",
]


def _sec_paragraphs(html: str) -> list[str]:
    text = _html_text(html)
    sentences = re.split(r"(?<=[.!?])\s+", text)
    paragraphs = []
    for index, sentence in enumerate(sentences):
        if any(keyword in sentence.lower() for keyword in SEC_KEYWORDS):
            window = " ".join(sentences[max(0, index - 1):index + 2])
            if 60 <= len(window) <= 3000:
                paragraphs.append(window)
    seen = set()
    unique = []
    for paragraph in paragraphs:
        if paragraph not in seen:
            seen.add(paragraph)
            unique.append(paragraph)
    return unique


def fetch_sec(progress, since: str, known_urls: set[str]) -> list[dict]:
    cutoff = (datetime.strptime(since, "%Y-%m-%d") - timedelta(days=90)).strftime("%Y-%m-%d")
    payload = _http_json(SEC_SUBMISSIONS, headers=SEC_HEADERS)
    recent = payload["filings"]["recent"]
    filings = []
    for index, form in enumerate(recent["form"]):
        date = recent["filingDate"][index]
        if date < cutoff:
            continue
        items = recent["items"][index] or ""
        if form in ("10-K", "10-Q") or (
                form == "8-K" and re.search(r"\b1\.01\b|\b1\.02\b|\b2\.01\b", items)):
            filings.append({
                "form": form, "date": date,
                "accession": recent["accessionNumber"][index],
                "doc": recent["primaryDocument"][index],
            })
    records = []
    for filing in filings:
        accession = filing["accession"].replace("-", "")
        url = f"{SEC_ARCHIVE}/{accession}/{filing['doc']}"
        if url in known_urls:
            continue
        status, body = _http(url, headers=SEC_HEADERS)
        if status != 200:
            continue
        hits = [paragraph for paragraph in _sec_paragraphs(body.decode("utf-8", "replace"))
                if any(keyword in paragraph.lower() for keyword in SEC_KEYWORDS)]
        hits.sort(key=lambda paragraph: (
            -sum(1 for keyword in ("backlog", "customer concentration",
                                   "remaining performance obligation")
                 if keyword in paragraph.lower()),
            len(paragraph),
        ))
        for paragraph in hits[:12]:
            records.append(_other_record(
                "sec", title=f"{filing['form']} {filing['date']} - contract passage",
                date=filing["date"], url=url, party="", value="",
                description=paragraph, kind="相关",
            ))
        time.sleep(1.0)
    progress({"phase": "contract:sec",
              "msg": f"[{_ts()}] SEC 文件检查完成，新增 {len(records)} 条"})
    return records


# --- Merge ---------------------------------------------------------------

def _write_records(records: list[dict]) -> None:
    records.sort(key=lambda item: item.get("d") or "", reverse=True)
    tmp = CONTRACTS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
    if CONTRACTS.exists():
        shutil.copy2(CONTRACTS, CONTRACTS.with_suffix(".json.bak"))
    os.replace(tmp, CONTRACTS)


def update(progress=None, do_translate: bool = True, since: str = "") -> dict:
    """Fetch new contract records from every available source and merge them."""
    if progress is None:
        progress = lambda message: None  # noqa: E731
    existing = json.loads(CONTRACTS.read_text(encoding="utf-8"))
    known_slugs = {record.get("s") for record in existing}
    known_urls = {record.get("u") for record in existing}
    known_piids = {record.get("t", "").split(" | ")[0] for record in existing
                   if record.get("src") == "usaspending"}
    if not since:
        since = max((record.get("d") or "" for record in existing), default="")
    if not since:
        since = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")

    new_records: list[dict] = []
    errors: list[str] = []
    steps = (
        ("X", lambda: build_x_records(fetch_x(progress, since), do_translate, progress,
                                      known_slugs)),
        ("USAspending", lambda: fetch_usaspending(progress, since, known_urls, known_piids)),
        ("Palantir IR", lambda: fetch_ir(progress, known_urls, do_translate)),
        ("DoD", lambda: fetch_dod(progress, known_urls)),
        ("SEC", lambda: fetch_sec(progress, since, known_urls)),
    )
    for name, step in steps:
        progress({"phase": "contract:source",
                  "msg": f"[{_ts()}] 检查合同来源：{name}..."})
        try:
            new_records.extend(step())
        except Exception as error:  # noqa: BLE001 - one source must not stop the rest
            errors.append(name)
            progress({"phase": "contract:error",
                      "msg": f"[{_ts()}] {name} 更新失败，跳过: {error}"})

    fresh = []
    for record in new_records:
        if record["s"] in known_slugs:
            continue
        known_slugs.add(record["s"])
        fresh.append(record)

    if fresh:
        _write_records(existing + fresh)
        import enrich_contracts
        enrich_contracts.main()
    progress({"phase": "contract:done",
              "msg": f"[{_ts()}] 合同更新完成：新增 {len(fresh)} 条"
                     + (f"，{len(errors)} 个来源失败" if errors else "")})
    summary = {"new": len(fresh), "total": len(existing) + len(fresh)}
    if errors:
        summary["error"] = "、".join(errors) + " 更新失败"
    return summary


if __name__ == "__main__":
    def _print(message: dict) -> None:
        print(message.get("msg", ""), flush=True)

    summary = update(_print)
    print(json.dumps(summary, ensure_ascii=False))
