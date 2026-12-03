"""customer_qa.py: spec checks, dataset rows, the generated page and the HTML export (no network)."""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import customer_qa as Q  # noqa: E402

SPEC = {
    "company": "Acme", "title": "Acme: Moving to Tableau Cloud", "headline": "Three questions", "intro": "Each card…",
    "exclude_names": ["Pat"], "block_labels": ["Today", "On Cloud", "What it means"],
    "compare": {"left": "Tableau Server", "right": "Tableau Cloud"},
    "questions": [
        {"id": "Q1", "question": "Can we build our own admin reporting?", "context": "Admin questions matter.",
         "badge": "Built in", "tone": "good", "blocks": ["a", "b", "c"], "sources": ["https://help.tableau.com"],
         "checklist": [{"item": "Raw SQL", "left": "Yes", "right": "No: APIs instead"}],
         "charts": [{"title": "Storage (TB)", "label": "Standard", "value": 1, "display": "1 TB"}]},
        {"id": "Q2", "question": "Who controls upgrades?", "badge": "Handled for you", "blocks": ["a", "b", "c"],
         "sources": ["https://help.tableau.com"]},
    ],
}


class CheckTest(unittest.TestCase):
    def test_clean_spec_passes(self):
        errors, warnings = Q.check(copy.deepcopy(SPEC))
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_excluded_name_is_an_error(self):
        s = copy.deepcopy(SPEC)
        s["questions"][0]["blocks"][2] = "Pat can rebuild it."
        errors, _ = Q.check(s)
        self.assertTrue(any("Pat" in e for e in errors))

    def test_grading_badge_and_offer_warn(self):
        s = copy.deepcopy(SPEC)
        s["questions"][0]["badge"] = "Partly true"
        s["questions"][1]["blocks"][2] = "We'll rebuild your queries."
        _, warnings = Q.check(s)
        self.assertTrue(any("grades" in w for w in warnings))
        self.assertTrue(any("offers" in w for w in warnings))
        s["allow_offers"] = True
        _, warnings = Q.check(s)
        self.assertFalse(any("offers" in w for w in warnings))

    def test_block_count_must_match_labels(self):
        s = copy.deepcopy(SPEC)
        s["questions"][1]["blocks"] = ["a"]
        errors, _ = Q.check(s)
        self.assertTrue(any("Q2: 1 blocks" in e for e in errors))

    def test_checklist_needs_compare_headings(self):
        s = copy.deepcopy(SPEC)
        s.pop("compare")
        errors, _ = Q.check(s)
        self.assertTrue(any("compare" in e for e in errors))


class PageTest(unittest.TestCase):
    def test_rows_have_a_question_row_each(self):
        data = Q.rows(copy.deepcopy(SPEC))
        kinds = [r["Row Type"] for r in data]
        self.assertEqual(kinds.count("Question"), 2)   # Q2 has no checklist but still gets a card
        self.assertEqual(kinds.count("Checklist"), 1)
        self.assertEqual(kinds.count("Chart"), 1)
        self.assertEqual(len({tuple(sorted(r)) for r in data}), 1)   # one fixed schema

    def test_page_queries_match_layers(self):
        s = copy.deepcopy(SPEC)
        queries, app_js = Q.page(s, "src/logo.png")
        self.assertEqual(set(queries), {"questions", "checks", "charts"})
        self.assertIn("single", app_js)
        s["questions"][0].pop("checklist")
        s["questions"][0].pop("charts")
        s.pop("compare")
        queries, app_js = Q.page(s, None)
        self.assertEqual(set(queries), {"questions"})   # empty layers would fail the Cloud query check
        self.assertNotIn("checklist", app_js)
        self.assertNotIn("logo", app_js)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_app_js_is_valid_javascript(self):
        _, app_js = Q.page(copy.deepcopy(SPEC), None)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(app_js)
        try:
            r = subprocess.run(["node", "--check", f.name], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        finally:
            os.remove(f.name)

    def test_html_export_is_self_contained(self):
        tmp = tempfile.mkdtemp()
        try:
            with mock.patch.object(Q, "demo_dir", lambda slug: tmp):
                s = copy.deepcopy(SPEC)
                out = Q.export_html("acme", s, Q.rows(s))
            doc = open(out, encoding="utf-8").read()
            self.assertIn("AIO.start(", doc)
            self.assertIn("var ROWS=", doc)
            self.assertNotIn('src="http', doc)   # nothing loaded from outside
            self.assertIn(json.dumps("Can we build our own admin reporting?"), doc)
        finally:
            shutil.rmtree(tmp)


class BrandTest(unittest.TestCase):
    def test_fonts_skip_icon_and_generic(self):
        css = "body{font-family:'FontAwesome'} h1{font-family: 'DM Sans', sans-serif} p{font-family:inherit}"
        self.assertEqual(Q._fonts(css, ["https://fonts.googleapis.com/css?family=Roboto:400|Lato"]),
                         ["Roboto", "Lato", "DM Sans"])

    def test_saturated_filters_greys(self):
        self.assertTrue(Q._saturated(Q._rgb("#8DC640")))
        self.assertFalse(Q._saturated(Q._rgb("#3B3C40")))
        self.assertFalse(Q._saturated(Q._rgb("#FFFFFF")))


if __name__ == "__main__":
    unittest.main()
