#!/usr/bin/env python3
"""Regression tests for listing titles that readers can tell apart.

Upstream headings are frequently just "Overview" or "Announcements"; 2745 of
5663 docs pages shared a title, so lists showed rows of identical labels.
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from gen_docs_json import disambiguate_titles


def article(slug, path, en, zh=None):
    return {"s": slug, "u": "https://www.palantir.com" + path,
            "t": en, "tt": zh or en}


class ListingTitles(unittest.TestCase):
    def test_shared_headings_become_unique(self):
        articles = [
            article("foundry-announcements", "/docs/foundry/announcements/",
                    "Announcements", "公告"),
            article("foundry-announcements-2026-09", "/docs/foundry/announcements/2026-09/",
                    "Announcements", "公告"),
            article("foundry-announcements-2025-01", "/docs/foundry/announcements/2025-01/",
                    "Announcements", "公告"),
            article("apollo-managing-products", "/docs/apollo/managing-products/",
                    "Overview", "概述"),
            article("apollo-managing-modules", "/docs/apollo/managing-modules/",
                    "Overview", "概述"),
        ]
        disambiguate_titles(articles)
        for key in ("t", "tt"):
            titles = [a[key] for a in articles]
            self.assertEqual(len(set(titles)), len(titles), titles)
        monthly = next(a for a in articles if a["s"] == "foundry-announcements-2026-09")
        self.assertIn("2026-09", monthly["tt"])

    def test_unique_heading_is_left_alone(self):
        articles = [article("foundry-iceberg", "/docs/foundry/iceberg/",
                            "Iceberg tables in Foundry", "Foundry 中的 Iceberg 表")]
        disambiguate_titles(articles)
        self.assertEqual(articles[0]["tt"], "Foundry 中的 Iceberg 表")
        self.assertNotIn("tt0", articles[0])

    def test_raw_heading_is_preserved_for_section_lookup(self):
        articles = [
            article("apollo-managing-products", "/docs/apollo/managing-products/",
                    "Overview", "概述"),
            article("apollo-managing-modules", "/docs/apollo/managing-modules/",
                    "Overview", "概述"),
        ]
        disambiguate_titles(articles)
        for a in articles:
            self.assertEqual(a["tt0"], "概述")
            self.assertEqual(a["t0"], "Overview")

    def test_hyphen_and_underscore_paths_stay_distinct(self):
        articles = [
            article("foundry-geospatial-example-workflows",
                    "/docs/foundry/geospatial/example-workflows/", "Example workflows", "示例工作流程"),
            article("foundry-geospatial-example_workflows",
                    "/docs/foundry/geospatial/example_workflows/", "Example workflows", "示例工作流程"),
        ]
        disambiguate_titles(articles)
        self.assertNotEqual(articles[0]["tt"], articles[1]["tt"])

    def test_cross_product_paths_stay_distinct(self):
        articles = [
            article("foundry-api", "/docs/foundry/api/", "Introduction", "简介"),
            article("apollo-api", "/docs/apollo/api/", "Introduction", "简介"),
        ]
        disambiguate_titles(articles)
        self.assertNotEqual(articles[0]["tt"], articles[1]["tt"])


if __name__ == "__main__":
    unittest.main()
