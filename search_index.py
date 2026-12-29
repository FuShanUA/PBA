#!/usr/bin/env python3
"""Full-text search index for the Palantir archive.

Builds a SQLite FTS5 database (``data/search.sqlite``) over every locally
stored page of the three sources (blog / website / docs), in both the English
and the Chinese variant. ``server.py`` exposes it through ``GET /api/search``.

CJK text is not word-segmented by the default FTS5 tokenizer, so every wide
character is padded with spaces before indexing and query terms are turned into
phrase matches over the same padding. That keeps one- and two-character Chinese
queries working without an external segmenter.

Usage:
    python3 search_index.py build [--full] [--source docs] [--quiet]
    python3 search_index.py stats
    python3 search_index.py verify

A build never commits an index that is missing a page the archive still holds:
rows are removed only when the archive no longer wants them, and the transaction
is rolled back if any wanted document failed to index. ``verify`` reports the
same comparison against the live index without rebuilding.
"""

import argparse
import json
import os
import re
import sqlite3
import sys
import time
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(ROOT, "data", "search.sqlite")
SEMANTIC_DB = os.path.join(ROOT, "data", "semantic.sqlite")
INDEX_JSON = os.path.join(ROOT, "data", "index.json")

# Characters that carry no word boundaries of their own.
WIDE = (
    "\u3000-\u303f\u3040-\u30ff\u3130-\u318f\u3400-\u4dbf"
    "\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef"
)
WIDE_RE = re.compile("[" + WIDE + "]")
WIDE_PAD_RE = re.compile("([" + WIDE + "])")
MARKS = "\x01\x02"
# Drop a space between two wide characters, tolerating a highlight marker.
UNSEG_A = re.compile("(?<=[" + WIDE + "])[ \t]+(?=[" + MARKS + "]?[" + WIDE + "])")
UNSEG_B = re.compile("(?<=[" + MARKS + "])[ \t]+(?=[" + WIDE + "])")
# A space between two closing/opening markers is only padding when both sides
# are wide characters; otherwise it separates two real Latin words.
UNSEG_C = re.compile("(?<=[" + WIDE + "])\x02[ \t]+\x01(?=[" + WIDE + "])")
WS_RE = re.compile(r"\s+")

DROP_TAGS = (
    "head", "script", "style", "svg", "noscript", "template", "iframe",
    "nav", "footer", "form", "button", "select", "option",
)
BLOCK_TAGS = (
    "p", "div", "li", "ul", "ol", "tr", "td", "th", "pre", "br", "hr",
    "section", "article", "blockquote", "figcaption", "dt", "dd",
    "h1", "h2", "h3", "h4", "h5", "h6",
)
BODY_LIMIT = 60000


# --------------------------------------------------------------------------
# Text handling
# --------------------------------------------------------------------------

def segment(text):
    """Pad every wide character with spaces so FTS5 emits one token per char."""
    return WS_RE.sub(" ", WIDE_PAD_RE.sub(r" \1 ", text)).strip()


def unsegment(text):
    """Undo :func:`segment` for display, keeping highlight markers in place."""
    previous = None
    while previous != text:
        previous = text
        text = UNSEG_A.sub("", text)
        text = UNSEG_B.sub("", text)
        text = UNSEG_C.sub("\x02\x01", text)
    return text


def _chunks(query):
    """Split a user query into (is_wide, text) runs."""
    out = []
    buf = ""
    buf_wide = None
    for ch in query:
        if WIDE_RE.match(ch):
            if buf and buf_wide is False:
                out.append((False, buf))
                buf = ""
            buf_wide = True
            buf += ch
        elif ch.isalnum() or ch in "_-.@+#":
            if buf and buf_wide is True:
                out.append((True, buf))
                buf = ""
            buf_wide = False
            buf += ch
        else:
            if buf:
                out.append((bool(buf_wide), buf))
                buf = ""
            buf_wide = None
    if buf:
        out.append((bool(buf_wide), buf))
    return out


def build_match(query):
    """Translate a user query into an FTS5 MATCH expression."""
    parts = []
    for is_wide, text in _chunks(query or ""):
        if is_wide:
            parts.append('"%s"' % " ".join(text))
            continue
        token = text.strip("_-.@+#")
        if not token:
            continue
        if len(token) >= 3 and token.isascii() and token.isalpha():
            parts.append(token + "*")
        else:
            parts.append('"%s"' % token.replace('"', ""))
    if not parts:
        return ""
    return " AND ".join(parts)


def extract_text(path):
    """Return (headings, body) plain text for a stored HTML page."""
    try:
        from lxml import html as lxml_html
    except ImportError:
        lxml_html = None
    with open(path, "rb") as handle:
        raw = handle.read()
    if lxml_html is None:
        text = re.sub(rb"(?is)<(script|style|svg|head)[^>]*>.*?</\1>", b" ", raw)
        text = re.sub(rb"(?s)<[^>]+>", b" ", text)
        return [], WS_RE.sub(" ", text.decode("utf-8", "ignore"))[:BODY_LIMIT]
    try:
        tree = lxml_html.fromstring(raw)
    except Exception:
        return [], ""
    if tree is None:
        return [], ""
    for element in list(tree.iter(*DROP_TAGS)):
        try:
            element.drop_tree()
        except Exception:
            pass
    headings = []
    for level in ("h1", "h2", "h3"):
        for element in tree.iter(level):
            value = WS_RE.sub(" ", element.text_content() or "").strip()
            if value:
                headings.append(value)
    for element in tree.iter(*BLOCK_TAGS):
        element.tail = (element.tail or "") + "\n"
    body = WS_RE.sub(" ", tree.text_content() or "").strip()
    return headings, body[:BODY_LIMIT]


# --------------------------------------------------------------------------
# Index construction
# --------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS state(
  slug TEXT NOT NULL,
  lang TEXT NOT NULL,
  source TEXT NOT NULL,
  path TEXT NOT NULL,
  mtime REAL NOT NULL,
  size INTEGER NOT NULL,
  PRIMARY KEY(slug, lang)
);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS pages USING fts5(
  slug UNINDEXED,
  source UNINDEXED,
  lang UNINDEXED,
  title,
  body,
  tokenize = "unicode61 remove_diacritics 2"
);
"""


def connect(path=None, readonly=False):
    """Open the index database.

    Read-only connections skip the DDL entirely. The server opens one per
    request, and letting it run CREATE statements means a request landing
    mid-rebuild either fails or races the writer.
    """
    path = path or DB_PATH
    if readonly:
        uri = "file:%s?mode=ro" % path.replace("?", "%3f")
        conn = sqlite3.connect(uri, uri=True, timeout=10)
        conn.execute("PRAGMA query_only=1")
        return conn
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, timeout=60)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=60000")
    conn.executescript(SCHEMA)
    return conn


def _remove_files(*paths):
    for candidate in paths:
        try:
            os.remove(candidate)
        except FileNotFoundError:
            pass


# Consecutive per-page failures that turn a rebuild into an abort. A locked or
# full database would otherwise skip every page and still report success.
SKIP_STREAK_LIMIT = 25


def desired_documents(source_filter=None):
    """Yield one record per (page, language) that should be searchable."""
    with open(INDEX_JSON, encoding="utf-8") as handle:
        index = json.load(handle)
    for article in index.get("articles", []):
        source = article.get("source") or "blog"
        if source_filter and source != source_filter:
            continue
        slug = article.get("s")
        if not slug:
            continue
        description = article.get("ds") or article.get("sn") or ""
        for lang, path_key, title_key in (("en", "hp", "t"), ("zh", "hz", "tt")):
            path = article.get(path_key)
            if not path:
                continue
            absolute = path if os.path.isabs(path) else os.path.join(ROOT, path)
            if not os.path.isfile(absolute):
                continue
            yield {
                "slug": slug,
                "source": source,
                "lang": lang,
                "path": absolute,
                "rel": path,
                "title": article.get(title_key) or article.get("t") or "",
                "alt_title": article.get("t") or "",
                "description": description,
            }
    # Patents, contracts and videos are stored as JSON records rendered by a
    # single template, so there is no per-record HTML file to extract. Index
    # the title and abstract directly and track the JSON file's mtime instead.
    for source, filename in (("patent", "patents.json"),
                             ("contract", "contracts.json"),
                             ("video", "videos.json")):
        if source_filter and source != source_filter:
            continue
        record_path = os.path.join(ROOT, "data", filename)
        if not os.path.isfile(record_path):
            continue
        with open(record_path, encoding="utf-8") as handle:
            records = json.load(handle)
        for record in records:
            slug = record.get("s")
            if not slug:
                continue
            title_en = record.get("t") or ""
            title_zh = record.get("tt") or title_en
            abstract = record.get("ds") or record.get("sn") or ""
            for lang, title in (("zh", title_zh), ("en", title_en)):
                if lang == "zh" and record.get("ds_zh"):
                    description = record["ds_zh"]
                else:
                    description = abstract
                yield {
                    "slug": slug,
                    "source": source,
                    "lang": lang,
                    "path": record_path,
                    "rel": "data/" + filename,
                    "title": title,
                    "alt_title": title_en,
                    "description": description,
                    "body": " ".join(part for part in (title_en, description) if part),
                }


def _index_one(conn, doc):
    if doc.get("body") is not None:
        headings, body = [], doc["body"]
    else:
        headings, body = extract_text(doc["path"])
    # The translated title, the original title and the page headings overlap on
    # most pages; keep one copy of each so bm25 is not fed duplicates.
    parts, seen = [], set()
    for part in [doc["title"], doc["alt_title"]] + list(headings):
        part = (part or "").strip()
        key = part.casefold()
        if part and key not in seen:
            seen.add(key)
            parts.append(part)
    title = " \n ".join(parts)
    text = " ".join(part for part in (doc["description"], body) if part)
    conn.execute(
        "INSERT INTO pages(slug, source, lang, title, body) VALUES(?,?,?,?,?)",
        (doc["slug"], doc["source"], doc["lang"], segment(title), segment(text)),
    )
    stat = os.stat(doc["path"])
    conn.execute(
        "INSERT OR REPLACE INTO state(slug, lang, source, path, mtime, size)"
        " VALUES(?,?,?,?,?,?)",
        (doc["slug"], doc["lang"], doc["source"], doc["rel"],
         stat.st_mtime, stat.st_size),
    )


def _refuse_collapse(conn, wanted, full, source_filter=None):
    """Abort when the source list would wipe out a large part of the index.

    desired_documents() reads data/index.json. If that file is stale, truncated
    or missing a section, thousands of pages stop being "wanted" and would be
    deleted as stale. A collapse is almost always a bad input, not a real
    removal, so it needs an explicit --full rather than a quiet shrink.
    """
    if full:
        return
    before = dict(conn.execute("SELECT source, COUNT(*) FROM state GROUP BY source"))
    after = {}
    for doc in wanted.values():
        after[doc["source"]] = after.get(doc["source"], 0) + 1
    for source, count in before.items():
        # A scoped build only rebuilds its own source; the others are absent
        # from `wanted` by design and must not look like a collapse.
        if source_filter and source != source_filter:
            continue
        remaining = after.get(source, 0)
        if count and remaining * 2 < count:
            raise RuntimeError(
                "索引输入异常：%s 现有 %d 条，本次只识别出 %d 条，已中止以保留原索引。"
                "请先重建 data/index.json，确认无误后再用 --full 强制重建。"
                % (source, count, remaining))


def build(source_filter=None, full=False, quiet=False, progress=None):
    """Create or refresh the index. Returns a summary dict.

    A full rebuild writes to ``data/search.sqlite.build`` and only swaps it in
    with os.replace once it has committed and checkpointed. A failure therefore
    leaves the previous index intact instead of an empty file, and the server
    never reads a partially written database.
    """
    if progress is None:
        progress = lambda message: None
    started = time.time()
    work_path = DB_PATH + ".build" if full else DB_PATH
    if full:
        _remove_files(work_path, work_path + "-wal", work_path + "-shm")
    conn = connect(work_path)
    try:
        known = {}
        if not full:
            for slug, lang, path, mtime, size, source in conn.execute(
                    "SELECT slug, lang, path, mtime, size, source FROM state"):
                # A scoped rebuild re-indexes every page of that source, so its
                # recorded state must not make unchanged pages look current.
                if source_filter and source == source_filter:
                    continue
                known[(slug, lang)] = (path, mtime, size)

        wanted = {}
        for doc in desired_documents(source_filter):
            wanted[(doc["slug"], doc["lang"])] = doc

        _refuse_collapse(conn, wanted, full, source_filter)

        if full or source_filter:
            stale = []
        else:
            stale = [key for key in known if key not in wanted]
        if source_filter:
            # Only rows the archive no longer wants. Deleting the whole source
            # and re-adding just the changed pages silently dropped the rest.
            stale = [(slug, lang) for slug, lang in conn.execute(
                         "SELECT slug, lang FROM state WHERE source=?", (source_filter,))
                     if (slug, lang) not in wanted]
        changed = []
        for key, doc in wanted.items():
            previous = known.get(key)
            try:
                stat = os.stat(doc["path"])
            except OSError:
                continue
            if previous is None or previous[1] != stat.st_mtime \
                    or previous[2] != stat.st_size:
                changed.append(doc)

        progress("待处理 %d 个页面（全量约需两分钟）..." % len(changed))
        conn.execute("BEGIN IMMEDIATE")
        for slug, lang in stale:
            conn.execute("DELETE FROM pages WHERE slug=? AND lang=?",
                         (slug, lang))
            conn.execute("DELETE FROM state WHERE slug=? AND lang=?",
                         (slug, lang))
        skipped = 0
        streak = 0
        for position, doc in enumerate(changed, 1):
            try:
                conn.execute("DELETE FROM pages WHERE slug=? AND lang=?",
                             (doc["slug"], doc["lang"]))
                _index_one(conn, doc)
            except Exception as error:
                skipped += 1
                streak += 1
                progress("跳过 %s (%s): %s" % (doc["rel"], doc["lang"], error))
                if streak >= SKIP_STREAK_LIMIT:
                    raise RuntimeError(
                        "连续 %d 个页面写入失败，已中止；最后一个错误: %s"
                        % (streak, error))
                continue
            streak = 0
            if not quiet and position % 500 == 0:
                progress("已索引 %d/%d 个页面" % (position, len(changed)))
        # Every document the archive wants must be searchable before this
        # transaction is allowed to commit. A partial write rolls back instead
        # of leaving a quietly smaller index behind.
        present = {(slug, lang) for slug, lang in
                   conn.execute("SELECT slug, lang FROM pages")}
        absent = [wanted[key] for key in wanted.keys() - present]
        if absent:
            sample = "、".join("%s(%s)" % (doc["rel"], doc["lang"]) for doc in absent[:5])
            raise RuntimeError(
                "索引缺少 %d 个应可检索的页面，已回滚以保留原索引；例如 %s"
                % (len(absent), sample))
        pages = conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES('built_at', ?)",
            (datetime.now(timezone.utc).isoformat(),))
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES('pages', ?)",
            (str(pages),))
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()
    except BaseException:
        # BaseException so an interrupted rebuild also cleans up: the scratch
        # database is dropped and the live index stays as it was.
        try:
            conn.rollback()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass
        if full:
            _remove_files(work_path, work_path + "-wal", work_path + "-shm")
        raise
    if full:
        _remove_files(work_path + "-wal", work_path + "-shm")
        os.replace(work_path, DB_PATH)
        # Sidecars of the database we just replaced describe the old file;
        # leaving them behind would make the next reader replay a stale WAL.
        _remove_files(DB_PATH + "-wal", DB_PATH + "-shm")
    summary = {
        "indexed": len(changed),
        "skipped": skipped,
        "removed": len(stale),
        "pages": pages,
        "seconds": round(time.time() - started, 1),
        "bytes": os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0,
    }
    progress("索引完成：新增/更新 %(indexed)d，跳过 %(skipped)d，移除 %(removed)d，"
             "共 %(pages)d 条，用时 %(seconds).1fs" % summary)
    return summary


def available():
    return os.path.isfile(DB_PATH) and os.path.getsize(DB_PATH) > 0


def status():
    if not available():
        return {"available": False, "built": False}
    info = {"available": True, "built": True,
            "bytes": os.path.getsize(DB_PATH), "path": DB_PATH}
    try:
        conn = connect(readonly=True)
        for key, value in conn.execute("SELECT key, value FROM meta"):
            info[key] = value
        info["counts"] = dict(conn.execute(
            "SELECT source, COUNT(DISTINCT slug) FROM pages GROUP BY source"))
        conn.close()
    except Exception as error:
        info["error"] = str(error)
        info["available"] = False
    return info


def verify(limit=20):
    """Check the live index against the documents that should be searchable.

    Runs independently of a build, so drift left by an older run or an
    interrupted write is visible without rebuilding anything.
    """
    if not available():
        return {"ok": False, "reason": "索引文件不存在"}
    wanted = {(doc["slug"], doc["lang"]): doc for doc in desired_documents()}
    conn = connect(readonly=True)
    try:
        present = {(slug, lang) for slug, lang in
                   conn.execute("SELECT slug, lang FROM pages")}
        recorded = {(slug, lang) for slug, lang in
                    conn.execute("SELECT slug, lang FROM state")}
    finally:
        conn.close()
    missing = sorted(wanted.keys() - present)
    extra = sorted(present - wanted.keys())
    return {
        "ok": not missing and present == recorded,
        "expected": len(wanted),
        "indexed": len(present),
        "missing": ["%s (%s)" % (wanted[key]["rel"], key[1]) for key in missing[:limit]],
        "missing_count": len(missing),
        "stale": ["%s (%s)" % key for key in extra[:limit]],
        "stale_count": len(extra),
        "state_mismatch": len(present ^ recorded),
    }


# --------------------------------------------------------------------------
# Querying
# --------------------------------------------------------------------------

def clean_snippet(value):
    if not value:
        return ""
    text = unsegment(value)
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text.replace("\x01", "<mark>").replace("\x02", "</mark>").strip()


def search(q, lang="zh", source="all", limit=40, offset=0):
    """Run a full-text query. Returns a dict ready to be sent as JSON."""
    empty = {"query": q or "", "total": 0, "counts": {}, "results": []}
    match = build_match(q)
    if not match:
        return dict(empty, ok=True, mode="none", reason="empty_query")
    if not available():
        return dict(empty, ok=False, mode="none", reason="no_index")
    where = "pages MATCH ?"
    params = [match]
    scoped_where = where
    scoped_params = list(params)
    if source in ("blog", "website", "docs", "patent", "contract", "video"):
        # Facet counts stay global so the UI can show every source's hit count
        # while the result list is narrowed to the selected one.
        scoped_where += " AND source = ?"
        scoped_params.append(source)
    try:
        conn = connect(readonly=True)
    except Exception as error:
        return dict(empty, ok=False, mode="none", reason=str(error))
    try:
        counts = {}
        for row in conn.execute(
                "SELECT source, COUNT(DISTINCT slug) FROM pages WHERE "
                + where + " GROUP BY source", params):
            counts[row[0]] = row[1]
        window = (offset + limit) * 2 + 20
        rows = conn.execute(
            "SELECT slug, source, lang,"
            " bm25(pages, 0, 0, 0, 6.0, 1.0) AS score,"
            " snippet(pages, 3, char(1), char(2), ' ', 14) AS title_snip,"
            " snippet(pages, 4, char(1), char(2), ' … ', 26) AS body_snip"
            " FROM pages WHERE " + scoped_where + " ORDER BY score LIMIT ?",
            scoped_params + [window]).fetchall()
    except sqlite3.Error as error:
        conn.close()
        return dict(empty, ok=False, mode="none", reason=str(error))
    conn.close()

    grouped = {}
    order = []
    for slug, src, row_lang, score, title_snip, body_snip in rows:
        key = (src, slug)
        entry = grouped.get(key)
        if entry is None:
            grouped[key] = {"s": slug, "source": src, "lang": row_lang,
                            "score": score, "ts": title_snip, "sn": body_snip}
            order.append(key)
            continue
        if score < entry["score"]:
            entry["score"] = score
        if row_lang == lang:
            entry.update(lang=row_lang, ts=title_snip, sn=body_snip)
    results = [grouped[key] for key in order]
    if source in ("blog", "website", "docs"):
        total = counts.get(source, len(results))
    elif counts:
        total = sum(counts.values())
    else:
        total = len(results)
    return {
        "ok": True,
        "mode": "fts",
        "query": q or "",
        "total": total,
        "counts": counts,
        "results": [
            {"s": item["s"], "source": item["source"], "lang": item["lang"],
             "score": round(item["score"], 4),
             "ts": clean_snippet(item["ts"]), "sn": clean_snippet(item["sn"])}
            for item in results[offset:offset + limit]
        ],
    }


# --------------------------------------------------------------------------
# Semantic search
# --------------------------------------------------------------------------
#
# Keyword search only matches literal tokens, so a Chinese question never lands
# on an English title. Semantic search embeds the query and ranks by cosine
# similarity against the vectors built by tools/build_video_embeddings.py.

EMBED_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/embeddings"
EMBED_MODEL = "text-embedding-v4"
EMBED_DIMS = 1024
SEMANTIC_SOURCES = ("video",)


def _dashscope_key():
    env_path = "/Users/shanfu/cc/.baoyu-skills/.env"
    try:
        with open(env_path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line.startswith("DASHSCOPE_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        return None
    return None


def embed_query(text):
    """Return the query vector, or None when embedding is unavailable."""
    key = _dashscope_key()
    if not key or not text.strip():
        return None
    payload = json.dumps({"model": EMBED_MODEL, "input": [text.strip()[:2000]],
                          "dimensions": EMBED_DIMS,
                          "encoding_format": "float"}).encode()
    request = urllib.request.Request(
        EMBED_URL, data=payload,
        headers={"Authorization": "Bearer " + key,
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
        return data["data"][0]["embedding"]
    except Exception:
        return None


def semantic_available():
    return os.path.isfile(SEMANTIC_DB)


def _load_vectors(source):
    import sqlite3 as _sqlite3
    import struct as _struct
    conn = _sqlite3.connect(SEMANTIC_DB)
    try:
        rows = conn.execute(
            "SELECT slug, dim, vec FROM vectors WHERE source = ?", (source,)).fetchall()
    finally:
        conn.close()
    out = []
    for slug, dim, blob in rows:
        out.append((slug, _struct.unpack("<%df" % dim, blob)))
    return out


def _cosine(a, b):
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / (na ** 0.5 * nb ** 0.5)


def _video_lookup():
    path = os.path.join(ROOT, "data", "videos.json")
    try:
        with open(path, encoding="utf-8") as handle:
            records = json.load(handle)
    except (OSError, ValueError):
        return {}
    return {item.get("s"): item for item in records if item.get("s")}


def semantic_search(q, lang="zh", source="all", limit=40, offset=0,
                    threshold=0.25):
    """Rank by meaning. Returns the same shape as search() plus mode=semantic."""
    empty = {"query": q or "", "total": 0, "counts": {}, "results": []}
    if not semantic_available():
        return dict(empty, ok=False, mode="semantic", reason="no_vectors")
    vector = embed_query(q)
    if vector is None:
        return dict(empty, ok=False, mode="semantic", reason="embed_failed")

    sources = SEMANTIC_SOURCES if source in ("all", "") else (source,)
    if source not in ("all", "") and source not in SEMANTIC_SOURCES:
        return dict(empty, ok=True, mode="semantic", reason="source_not_embedded",
                    coverage=list(SEMANTIC_SOURCES))

    lookup = _video_lookup()
    scored = []
    counts = {}
    for src in sources:
        if src not in SEMANTIC_SOURCES:
            continue
        for slug, vec in _load_vectors(src):
            score = _cosine(vector, vec)
            if score < threshold:
                continue
            scored.append((score, src, slug))
    scored.sort(key=lambda item: item[0], reverse=True)
    for _, src, _ in scored:
        counts[src] = counts.get(src, 0) + 1

    results = []
    for score, src, slug in scored[offset:offset + limit]:
        record = lookup.get(slug, {}) if src == "video" else {}
        title = (record.get("tt") or record.get("t") or "") if lang == "zh" \
            else (record.get("t") or record.get("tt") or "")
        body = record.get("ds_zh") or record.get("ds") or record.get("sn") or ""
        body = " ".join(body.split())[:180]
        results.append({"s": slug, "source": src, "lang": lang,
                        "score": round(score, 4),
                        "ts": clean_snippet(title),
                        "sn": clean_snippet(body)})
    return {"ok": True, "mode": "semantic", "query": q or "",
            "total": len(scored), "counts": counts, "results": results,
            "coverage": list(SEMANTIC_SOURCES)}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Palantir archive search index")
    parser.add_argument("command", choices=["build", "stats", "verify"])
    parser.add_argument("--full", action="store_true",
                        help="discard the existing index and rebuild everything")
    parser.add_argument("--source", choices=["blog", "website", "docs", "patent", "contract", "video"])
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if args.command == "stats":
        print(json.dumps(status(), ensure_ascii=False, indent=2))
        return 0

    if args.command == "verify":
        result = verify()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1

    def report(message):
        if not args.quiet:
            print(message, flush=True)

    summary = build(source_filter=args.source, full=args.full,
                    quiet=args.quiet, progress=report)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
