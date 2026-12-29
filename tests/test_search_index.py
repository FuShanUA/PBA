#!/usr/bin/env python3
"""Regression tests for the search index's refusal to lose pages quietly.

A scoped rebuild once deleted every row of a source and re-added only the
pages whose file had changed, silently dropping the rest. These tests pin the
guards that make that class of loss impossible to commit.
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import search_index


def write_page(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("<html><body><article><h1>%s</h1><p>%s</p></article></body></html>"
                     % (text, text))
    return rel


class IndexSafety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tmp, "data"))
        self.articles = []
        for number in range(4):
            slug = "docs-page-%d" % number
            en = write_page(self.tmp, "content/docs/%s/page.html" % slug, "Page %d" % number)
            zh = write_page(self.tmp, "content/docs/%s/page_zh.html" % slug, "页面 %d" % number)
            self.articles.append({"s": slug, "source": "docs", "t": "Page %d" % number,
                                  "tt": "页面 %d" % number, "hp": en, "hz": zh})
        blog_en = write_page(self.tmp, "articles/post/page.html", "Post")
        blog_zh = write_page(self.tmp, "articles/post/page_zh.html", "文章")
        self.blog = {"s": "post", "source": "blog", "t": "Post", "tt": "文章",
                     "hp": blog_en, "hz": blog_zh}
        self.index_path = os.path.join(self.tmp, "data", "index.json")
        self.write_index(self.articles + [self.blog])
        self.saved = (search_index.ROOT, search_index.DB_PATH, search_index.INDEX_JSON)
        search_index.ROOT = self.tmp
        search_index.DB_PATH = os.path.join(self.tmp, "data", "search.sqlite")
        search_index.INDEX_JSON = self.index_path
        search_index.build(full=True, quiet=True)

    def tearDown(self):
        search_index.ROOT, search_index.DB_PATH, search_index.INDEX_JSON = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_index(self, articles):
        with open(self.index_path, "w", encoding="utf-8") as handle:
            json.dump({"articles": articles}, handle, ensure_ascii=False)

    def rows(self):
        conn = sqlite3.connect(search_index.DB_PATH)
        try:
            return {(slug, lang) for slug, lang in conn.execute("SELECT slug, lang FROM pages")}
        finally:
            conn.close()

    def test_scoped_rebuild_keeps_unchanged_pages(self):
        before = self.rows()
        self.assertEqual(len(before), 10)
        touched = os.path.join(self.tmp, self.articles[0]["hz"])
        os.utime(touched, (os.path.getmtime(touched) + 10, os.path.getmtime(touched) + 10))
        summary = search_index.build(source_filter="docs", quiet=True)
        self.assertEqual(summary["indexed"], 8)
        self.assertEqual(self.rows(), before)

    def test_scoped_build_ignores_other_sources(self):
        before = self.rows()
        search_index.build(source_filter="docs", quiet=True)
        self.assertEqual(self.rows(), before)
        self.assertIn(("post", "zh"), self.rows())

    def test_truncated_index_input_is_refused(self):
        before = self.rows()
        self.write_index(self.articles[:1])
        with self.assertRaises(RuntimeError):
            search_index.build(quiet=True)
        self.assertEqual(self.rows(), before)

    def test_unindexable_page_rolls_back(self):
        before = self.rows()
        original = search_index._index_one

        def fail_on_one(conn, doc):
            if doc["slug"] == "docs-page-2" and doc["lang"] == "zh":
                raise ValueError("simulated extraction failure")
            return original(conn, doc)

        search_index._index_one = fail_on_one
        try:
            with self.assertRaises(RuntimeError):
                search_index.build(full=True, quiet=True)
        finally:
            search_index._index_one = original
        self.assertEqual(self.rows(), before)

    def test_verify_reports_missing_rows(self):
        self.assertTrue(search_index.verify()["ok"])
        conn = sqlite3.connect(search_index.DB_PATH)
        conn.execute("DELETE FROM pages WHERE slug=? AND lang=?", ("docs-page-1", "zh"))
        conn.commit()
        conn.close()
        result = search_index.verify()
        self.assertFalse(result["ok"])
        self.assertEqual(result["missing_count"], 1)


if __name__ == "__main__":
    unittest.main()
