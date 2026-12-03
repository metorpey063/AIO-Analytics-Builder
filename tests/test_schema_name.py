"""Connector schema names stay short enough for Data Cloud's {connector}_{schema}_{HASH8} stream name."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "web-ui")]
import builder  # noqa: E402


class SchemaName(unittest.TestCase):
    def test_short_slugs_unchanged(self):
        for slug in ("acme_churn", "coeur_haul_parking_0ac05d", "ddi-actions", "a" * 32):
            self.assertEqual(builder.short_schema_name(slug), slug.replace("-", "_"))

    def test_long_slug_capped_and_unique(self):
        a = builder.short_schema_name("university_of_missouri_the_use_case_is_focused_o")
        b = builder.short_schema_name("university_of_missouri_the_use_case_is_about_gra")
        self.assertLessEqual(len(a), 32)
        self.assertNotEqual(a, b)
        # the field-hash variant (+7) and the retry suffix stay within the cap
        self.assertLessEqual(len(a) + 7, builder.SCHEMA_NAME_MAX)


if __name__ == "__main__":
    unittest.main()
