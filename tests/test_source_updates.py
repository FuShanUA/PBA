#!/usr/bin/env python3
"""Guarantees for the website and blog update paths.

The website scan only looked for new URLs, so 470 of 533 archived pages had not
been re-checked since July. The blog scan keyed on the URL slug, so Medium's URL
variants archived the same post up to three times.
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from incremental_scan import medium_post_id
from tools.dedup_blog import canonical_rank
from tools.repair_website_titles import promote_from_h1


class BlogIdentity(unittest.TestCase):
    def test_post_id_survives_url_variants(self):
        spellings = [
            "from-last-supper-to-first-breakfast-cb971128b0bf",
            "from-last-supper-to-\ufb01rst-breakfast-cb971128b0bf",
            "how-palantir-foundry-powers-bps-digital-transfor-mation-in-reliability-4c644e36b6fc",
            "how-palantir-foundry-powers-bps-digital-transformation-in-reliability-4c644e36b6fc",
        ]
        self.assertEqual(medium_post_id(spellings[0]), medium_post_id(spellings[1]))
        self.assertEqual(medium_post_id(spellings[2]), medium_post_id(spellings[3]))
        self.assertIsNone(medium_post_id("no-post-id-here"))

    def test_canonical_prefers_plain_ascii_slug(self):
        plain = {"s": "from-last-supper-to-first-breakfast-cb971128b0bf"}
        ligature = {"s": "from-last-supper-to-\ufb01rst-breakfast-cb971128b0bf"}
        self.assertLess(canonical_rank(plain), canonical_rank(ligature))


class WebsiteTitles(unittest.TestCase):
    def test_shared_title_takes_the_unique_h1(self):
        articles = [
            {"s": "partnerships-anaconda", "t": "Partnerships"},
            {"s": "partnerships-rackspace", "t": "Partnerships"},
        ]
        headings = {"partnerships-anaconda": "Palantir x Anaconda",
                    "partnerships-rackspace": "Palantir x Rackspace"}
        promoted = promote_from_h1(articles, headings)
        self.assertEqual(len(promoted), 2)
        self.assertEqual(promoted[0][2], "Palantir x Anaconda")

    def test_unique_title_is_not_replaced_by_its_h1(self):
        articles = [{"s": "about", "t": "About Palantir"}]
        headings = {"about": "Why We're Here"}
        self.assertEqual(promote_from_h1(articles, headings), [])

    def test_shared_h1_does_not_resolve_the_tie(self):
        articles = [{"s": "a", "t": "Partnerships"}, {"s": "b", "t": "Partnerships"}]
        headings = {"a": "Overview", "b": "Overview"}
        self.assertEqual(promote_from_h1(articles, headings), [])


class WebsiteRefreshPolicy(unittest.TestCase):
    def test_rolling_batch_covers_the_archive(self):
        from scrapers.scrape_website import REFRESH_BATCH, REFRESH_MAX_AGE_DAYS
        self.assertGreater(REFRESH_BATCH, 0)
        self.assertGreater(REFRESH_MAX_AGE_DAYS, 0)
        # A daily run must revisit the whole archive within a bounded window.
        self.assertLessEqual(533 / REFRESH_BATCH, 14)


if __name__ == "__main__":
    unittest.main()
