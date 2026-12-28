#!/usr/bin/env python3
"""Lightweight dev server for the Palantir blog archive.

Serves static files (index.html, data/, articles/, content/) on the root,
plus a JSON API at /api/* for the content-update UI:

  GET  /api/status            -> current source counts + last-scan times
  GET  /api/search            -> full-text search over blog/website/docs
                                 query: q, lang, source, limit, offset
  POST /api/update            -> stream SSE progress while scanning sources
                                 body: {"sources":["blog","website"], "translate":true}

Run:  python3 server.py [--port 8765] [--host 0.0.0.0]
"""

import json, os, posixpath, sys, threading, queue, time, urllib.parse, argparse
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import scan_api
import search_index

# Lock so only one update runs at a time
_update_lock = threading.Lock()
_update_running = {"active": False}

INDEX_JSON = os.path.join(ROOT, "data", "index.json")

# Archived pages keep the href values they had on palantir.com, so a click
# inside the reader asks this server for paths like /docs/foundry/... that do
# not exist on disk. Map them back onto the stored files. Blog posts live on
# their own host, so the two keyspaces are kept apart.
_archive_cache = {"mtime": None, "maps": {"www": {}, "blog": {}}}

# Where to send a link we do not archive, based on the page it was clicked from.
UPSTREAM_BY_PREFIX = (
    ("articles/", "https://blog.palantir.com"),
    ("content/docs/", "https://www.palantir.com"),
    ("content/website/", "https://www.palantir.com"),
)
BLOG_UPSTREAM = "https://blog.palantir.com"
ALIAS_JSON = os.path.join(ROOT, "data", "url_aliases.json")
_alias_cache = {"mtime": None, "aliases": {}}


def url_aliases():
    """Old palantir.com path -> current path, for pages the archive already has.

    Built by tools/resolve_url_aliases.py, which asks the live site where a
    renamed URL went. Without it those clicks bounce to the internet even
    though the page is on disk under its new slug.
    """
    try:
        mtime = os.path.getmtime(ALIAS_JSON)
    except OSError:
        return {}
    if _alias_cache["mtime"] == mtime:
        return _alias_cache["aliases"]
    try:
        with open(ALIAS_JSON, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return _alias_cache["aliases"]
    _alias_cache["mtime"] = mtime
    _alias_cache["aliases"] = data.get("aliases", {}) or {}
    return _alias_cache["aliases"]
LOCAL_PREFIXES = (
    "content/", "articles/", "data/", "images/", "extensions/",
    "tools/", "scrapers/", "test-results/",
)
DOCS_DIR = os.path.join(ROOT, "content", "docs")


def fix_docs_anchors(data):
    """Strip the user-content- prefix the docs scraper left on heading ids.

    In-page links point at #write-back-data-with-actions while the stored
    heading carries id="user-content-write-back-data-with-actions", so every
    fragment jump inside the docs archive lands nowhere. No href in the corpus
    references the prefixed form, so dropping it is safe.
    """
    data = data.replace(b'id="user-content-', b'id="')
    return data.replace(b"id='user-content-", b"id='")


def archive_paths():
    """Map original URL paths to (english, chinese) local files, per host."""
    try:
        mtime = os.path.getmtime(INDEX_JSON)
    except OSError:
        return _archive_cache["maps"]
    if _archive_cache["mtime"] == mtime:
        return _archive_cache["maps"]
    try:
        with open(INDEX_JSON, encoding="utf-8") as f:
            index = json.load(f)
    except Exception:
        return _archive_cache["maps"]
    maps = {"www": {}, "blog": {}}
    for article in index.get("articles", []):
        url = article.get("u") or ""
        english = article.get("hp") or ""
        if not url or not english:
            continue
        parsed = urllib.parse.urlparse(url)
        key = parsed.path.rstrip("/")
        if not key:
            continue
        if parsed.netloc in ("www.palantir.com", "palantir.com"):
            bucket = "www"
        elif parsed.netloc == "blog.palantir.com":
            bucket = "blog"
        else:
            continue
        maps[bucket][key] = (english, article.get("hz") or english)
    _archive_cache["mtime"] = mtime
    _archive_cache["maps"] = maps
    return maps


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # quiet

    def _send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_search(self, query_string):
        """Full-text search across every source.

        Query params: q, lang (zh|en), source (all|blog|website|docs),
        limit, offset, mode (keyword|semantic). Results carry only the slug plus
        a snippet; the front end joins them against the loaded data for titles.
        """
        params = urllib.parse.parse_qs(query_string)

        def one(key, default):
            values = params.get(key)
            return values[0] if values else default

        try:
            limit = max(1, min(200, int(one("limit", "40"))))
            offset = max(0, int(one("offset", "0")))
        except ValueError:
            limit, offset = 40, 0
        try:
            query = one("q", "")
            lang = one("lang", "zh")
            source = one("source", "all")
            if one("mode", "keyword") == "semantic":
                result = search_index.semantic_search(
                    q=query, lang=lang, source=source,
                    limit=limit, offset=offset)
            else:
                result = search_index.search(
                    q=query, lang=lang, source=source,
                    limit=limit, offset=offset)
        except Exception as e:
            self._send_json(500, {"ok": False, "error": str(e)})
            return
        self._send_json(200 if result.get("ok") else 503, result)

    def _handle_review(self):
        """Handle review actions: approve, exclude, delete pending articles.
        Body: {"action":"approve"|"exclude"|"delete", "slugs":["slug1","slug2"], "source":"website"}
        """
        length = int(self.headers.get("Content-Length", 0))
        try:
            raw = self.rfile.read(length) if length > 0 else b"{}"
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            self._send_json(400, {"error": "invalid JSON body"})
            return
        action = body.get("action", "")
        slugs = body.get("slugs", [])
        source = body.get("source", "website")
        if action not in ("approve", "exclude", "delete") or not slugs:
            self._send_json(400, {"error": "need action and slugs"})
            return
        try:
            result = scan_api.review_pending(source, slugs, action)
            self._send_json(200, result)
        except Exception as e:
            self._send_json(500, {"error": str(e)})

    def _referer_path(self):
        referer = self.headers.get("Referer") or ""
        try:
            return urllib.parse.urlparse(referer).path
        except ValueError:
            return ""

    def _serve_archived(self, parsed, rel):
        """Answer a root-relative palantir.com link from the local archive.

        Links we do not store are redirected to the live site, which is what
        the reader's own link rewriting already does for external docs pages.
        The Referer decides the language, since the href carries no locale.
        """
        if rel.startswith(LOCAL_PREFIXES):
            return False
        # Stored hrefs occasionally carry ../ segments, so normalize before
        # both the archive lookup and the prefix guard.
        key = posixpath.normpath("/" + rel)
        if key.lstrip("/").startswith(LOCAL_PREFIXES):
            return False
        referer = self._referer_path()
        upstream = None
        for prefix, host in UPSTREAM_BY_PREFIX:
            if referer.lstrip("/").startswith(prefix):
                upstream = host
                break
        maps = archive_paths()
        # A blog page linking to /some-post means blog.palantir.com, so try that
        # keyspace first; otherwise www.palantir.com wins.
        order = ("blog", "www") if upstream == BLOG_UPSTREAM else ("www", "blog")
        alias = url_aliases().get(key)
        candidates = (key, alias) if alias and alias != key else (key,)
        for candidate in candidates:
            for name in order:
                entry = maps[name].get(candidate)
                if entry:
                    chinese = referer.endswith("_zh.html")
                    self._serve_file(entry[1] if chinese else entry[0])
                    return True
        if upstream:
            target = upstream + key + ("/" if rel.endswith("/") else "")
            if parsed.query:
                target += "?" + parsed.query
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return True
        return False

    def _serve_file(self, rel_path):
        # Prevent path traversal
        safe = os.path.normpath(os.path.join(ROOT, rel_path))
        if not safe.startswith(ROOT):
            self._send_json(403, {"error": "forbidden"})
            return
        if not os.path.isfile(safe):
            # Chinese variant missing -> fall back to English version
            if rel_path.endswith("_zh.html"):
                en_path = rel_path[: -len("_zh.html")] + ".html"
                en_safe = os.path.normpath(os.path.join(ROOT, en_path))
                if en_safe.startswith(ROOT) and os.path.isfile(en_safe):
                    self._serve_file(en_path)
                    return
            self._send_json(404, {"error": "not found"})
            return
        ext = os.path.splitext(safe)[1].lower()
        ct = {
            ".html": "text/html; charset=utf-8", ".json": "application/json; charset=utf-8",
            ".js": "application/javascript", ".css": "text/css",
            ".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif",
            ".svg": "image/svg+xml", ".webp": "image/webp", ".ico": "image/x-icon",
            ".xml": "application/xml", ".txt": "text/plain",
        }.get(ext, "application/octet-stream")
        try:
            with open(safe, "rb") as f:
                data = f.read()
            if ext == ".html" and safe.startswith(DOCS_DIR + os.sep):
                data = fix_docs_anchors(data)
            self.send_response(200)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)
        except Exception as e:
            self._send_json(500, {"error": str(e)})

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/status":
            self._send_json(200, {
                "sources": scan_api.source_status(),
                "running": _update_running["active"],
                "search": search_index.status(),
            })
            return
        if path == "/api/search":
            self._handle_search(parsed.query)
            return
        if path == "/api/pending":
            # Return pending articles from index.json
            idx_path = os.path.join(ROOT, "data", "index.json")
            try:
                with open(idx_path, encoding="utf-8") as f:
                    idx = json.load(f)
                self._send_json(200, {"pending": idx.get("pending", [])})
            except Exception as e:
                self._send_json(500, {"error": str(e)})
            return
        # Static file serving
        if path == "/" or path == "":
            self._serve_file("index.html")
            return
        rel = path.lstrip("/")
        if not os.path.isfile(os.path.normpath(os.path.join(ROOT, rel))):
            if self._serve_archived(parsed, rel):
                return
        self._serve_file(rel)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/review":
            self._handle_review()
            return
        if parsed.path != "/api/update":
            self._send_json(404, {"error": "not found"})
            return

        # Parse body
        length = int(self.headers.get("Content-Length", 0))
        try:
            raw = self.rfile.read(length) if length > 0 else b"{}"
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            self._send_json(400, {"error": "invalid JSON body"})
            return

        sources = body.get("sources", [])
        do_translate = body.get("translate", True)
        valid = [s for s in sources if s in scan_api.SOURCES]
        if not valid:
            self._send_json(400, {"error": "no valid sources", "valid": scan_api.SOURCES})
            return

        if not _update_lock.acquire(blocking=False):
            self._send_json(409, {"error": "update already in progress"})
            return

        _update_running["active"] = True

        # SSE streaming response
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True  # signal close after handler returns

        msg_q = queue.Queue()

        def progress_cb(d):
            msg_q.put(d)

        def worker():
            try:
                scan_api.run_update(valid, progress=progress_cb, do_translate=do_translate)
            except Exception as e:
                msg_q.put({"phase": "fatal", "msg": f"异常: {e}"})
            finally:
                msg_q.put(None)  # sentinel
                _update_running["active"] = False
                _update_lock.release()

        t = threading.Thread(target=worker, daemon=True)
        t.start()

        # Stream SSE messages
        try:
            while True:
                try:
                    msg = msg_q.get(timeout=1.0)
                except queue.Empty:
                    # Send keepalive comment
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                if msg is None:
                    break
                data = json.dumps(msg, ensure_ascii=False)
                self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


class ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser(description="Palantir blog archive dev server")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="0.0.0.0")
    args = parser.parse_args()

    server = ThreadedHTTPServer((args.host, args.port), Handler)
    print(f"Server running at http://localhost:{args.port}")
    print(f"  Static files:  / (index.html)")
    print(f"  API status:    /api/status")
    print(f"  API search:    /api/search?q=...")
    print(f"  API update:    POST /api/update  (SSE stream)")
    print(f"Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.shutdown()


if __name__ == "__main__":
    main()
