#!/usr/bin/env python3
"""Guarantees for the offline mirror, the locale rule and retired pages."""

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.mirror_assets import clean_src, worth_mirroring
from scrapers import website_taxonomy


class MirrorSources(unittest.TestCase):
    def test_wayback_prefix_concatenation_is_repaired(self):
        broken = "https://web.archive.orghttps://miro.medium.com/v2/resize:fill:64:64/1*abc.png"
        self.assertEqual(clean_src(broken),
                         "https://miro.medium.com/v2/resize:fill:64:64/1*abc.png")

    def test_swallowed_attributes_are_trimmed(self):
        messy = "https://miro.medium.com/v2/x.png width=32 height=32"
        self.assertEqual(clean_src(messy), "https://miro.medium.com/v2/x.png")

    def test_protocol_relative_and_blank(self):
        self.assertEqual(clean_src("//cdn.example.com/a.png"), "https://cdn.example.com/a.png")
        self.assertEqual(clean_src("   "), "")

    def test_trackers_are_not_mirrored(self):
        self.assertFalse(worth_mirroring("https://medium.com/_/stat?event=post.clientViewed"))
        self.assertFalse(worth_mirroring("https://cdn.cookielaw.org/logos/a.png"))
        self.assertTrue(worth_mirroring("https://www.palantir.com/docs/resources/a.png"))
        self.assertFalse(worth_mirroring("../images/a.png"))


class LocaleRule(unittest.TestCase):
    def setUp(self):
        self.saved = website_taxonomy._locale_only
        website_taxonomy._locale_only = set()

    def tearDown(self):
        website_taxonomy._locale_only = self.saved

    def test_localized_variant_excluded_when_english_exists(self):
        path = "/newsroom/letters/2022-annual-letter/de/"
        self.assertTrue(website_taxonomy.is_non_english_url(path))
        self.assertTrue(website_taxonomy.is_non_content_path(path))

    def test_localized_page_kept_when_no_english_version(self):
        path = "/newsroom/letters/only-in-german/de/"
        website_taxonomy._locale_only = {path}
        self.assertFalse(website_taxonomy.is_non_english_url(path))
        self.assertFalse(website_taxonomy.is_non_content_path(path))

    def test_english_page_is_never_a_locale_variant(self):
        self.assertFalse(website_taxonomy.is_non_english_url("/newsroom/letters/x/en/"))


class RetiredPages(unittest.TestCase):
    def test_manifest_retired_status_hides_the_page(self):
        import gen_docs_json
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "docs_manifest.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"entries": {"gone": {"status": "retired"},
                                       "live": {"status": "ok"}}}, handle)
            saved = gen_docs_json.MANIFEST
            gen_docs_json.MANIFEST = path
            try:
                self.assertEqual(set(gen_docs_json.retired_slugs()), {"gone"})
            finally:
                gen_docs_json.MANIFEST = saved

    def test_retired_pages_travel_in_their_own_index_list(self):
        with open(os.path.join(ROOT, "data", "index.json"), encoding="utf-8") as handle:
            index = json.load(handle)
        self.assertIn("retired", index)
        current = {a["s"] for a in index["articles"]}
        for entry in index["retired"]:
            self.assertNotIn(entry["s"], current)
            self.assertTrue(entry.get("hp"))


if __name__ == "__main__":
    unittest.main()
