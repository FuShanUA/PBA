#!/usr/bin/env python3
"""Superseded revisions must stay reachable, and only real changes create one."""

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.page_history import entries, links, snapshot
from tools import update_docs


def write(path, text):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class Snapshots(unittest.TestCase):
    def test_snapshot_keeps_the_old_body_and_indexes_it(self):
        with tempfile.TemporaryDirectory() as d:
            write(os.path.join(d, "page.html"), "v1")
            write(os.path.join(d, "page_zh.html"), "一")
            snapshot(d, stamp="20261230-120000")
            write(os.path.join(d, "page.html"), "v2")
            snapshot(d, stamp="20261231-120000")
            self.assertEqual(len(entries(d)), 2)
            old = os.path.join(d, "history", "20261230-120000", "page.html")
            with open(old, encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "v1")
            labels = [label for label, _ in links(d, "zh")]
            self.assertEqual(labels, ["2026-12-31", "2026-12-30"])
            self.assertTrue(all(href.endswith("page_zh.html") for _, href in links(d, "zh")))
            self.assertTrue(all(href.endswith("page.html") for _, href in links(d, "en")))

    def test_no_snapshot_without_files(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(snapshot(d))
            self.assertEqual(entries(d), [])


class DocsStashResolution(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.saved = update_docs.CONTENT_DIR
        update_docs.CONTENT_DIR = self.tmp
        self.slug = "page"
        self.dir = os.path.join(self.tmp, self.slug)
        os.makedirs(self.dir)

    def tearDown(self):
        update_docs.CONTENT_DIR = self.saved
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def stash(self, old_body, new_body):
        write(os.path.join(self.dir, "page.html.prev"), old_body)
        write(os.path.join(self.dir, "page_zh.html.prev"), "旧译")
        write(os.path.join(self.dir, "page.html"), new_body)
        digest = update_docs.file_digest(os.path.join(self.dir, "page.html.prev"))
        return update_docs.resolve_stashed_pages({self.slug: digest})

    def test_real_change_archives_the_superseded_revision(self):
        identical, restored = self.stash("old body", "new body")
        self.assertEqual(identical, set())
        self.assertEqual(restored, set())
        versions = entries(self.dir)
        self.assertEqual(len(versions), 1)
        archived = os.path.join(self.dir, "history", versions[0]["stamp"], "page.html")
        with open(archived, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "old body")

    def test_identical_refetch_creates_no_revision(self):
        identical, _ = self.stash("same body", "same body")
        self.assertEqual(identical, {self.slug})
        self.assertEqual(entries(self.dir), [])


if __name__ == "__main__":
    unittest.main()
