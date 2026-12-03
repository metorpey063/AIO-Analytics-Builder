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


class DraftTest(unittest.TestCase):
    """draft() with Claude, the search and the page reads mocked."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = [mock.patch.object(Q, "demo_dir", lambda slug: self.tmp),
                        mock.patch.object(Q, "_search", lambda q: [
                            {"url": "https://help.tableau.com/current/online/en-us/adminview_insights.htm",
                             "title": "Admin Insights", "snippet": "90 days by default"},
                            {"url": "https://help.salesforce.com/s/articleView?id=1&language=en_US&type=1",
                             "title": "Retention", "snippet": "365 days"}]),
                        mock.patch.object(Q, "_page_text", lambda u: "" if "salesforce" in u else "Admin Insights keeps 90 days."),
                        mock.patch.object(Q, "_rendered", lambda urls: {u: "Rendered help article text." for u in urls})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp)

    def _spec(self, **over):
        s = copy.deepcopy(SPEC)
        s.update(over)
        for k in ("company", "exclude_names"):
            s.pop(k, None)
        return s

    def test_draft_writes_the_spec_with_the_se_choices(self):
        from revintel import llm
        replies = [{"questions": [{"id": "Q1", "question": "Can we build our own admin reporting?", "searches": ["admin insights"]},
                                  {"id": "Q2", "question": "Who controls upgrades?"}]},
                   self._spec(company="Claude's guess", theme="light")]
        with mock.patch.object(llm, "ask_json", side_effect=replies) as ask:
            out = Q.draft("acme_qa", "Acme", "Pat asked about admin reporting and upgrades.",
                          ["Tableau Server", "Tableau Cloud"], ["Pat"], "dark", progress=lambda m: None)
        self.assertEqual(ask.call_count, 2)            # questions, then the spec: no fix round needed
        self.assertEqual(out["errors"], [])
        spec = json.load(open(os.path.join(self.tmp, "acme_qa_qa.json")))
        self.assertEqual(spec["company"], "Acme")       # the SE's fields win over Claude's
        self.assertEqual(spec["theme"], "dark")
        self.assertEqual(spec["exclude_names"], ["Pat"])
        self.assertEqual(spec["compare"], {"left": "Tableau Server", "right": "Tableau Cloud"})
        research = json.load(open(os.path.join(self.tmp, "acme_qa_qa_research.json")))
        texts = [p["text"] for p in research["Q1"]]
        self.assertIn("Admin Insights keeps 90 days.", texts)
        self.assertIn("Rendered help article text.", texts)   # the script-only page was read in the browser
        prompt = ask.call_args_list[1].args[1]
        self.assertIn("help.tableau.com", prompt)

    def test_errors_get_one_fix_round(self):
        from revintel import llm
        bad = self._spec()
        bad["questions"][1]["blocks"] = ["only one"]
        replies = [{"questions": [{"id": "Q1", "question": "q"}]}, bad, self._spec()]
        with mock.patch.object(llm, "ask_json", side_effect=replies) as ask:
            out = Q.draft("acme_qa", "Acme", "questions", ["Tableau Server", "Tableau Cloud"], [], progress=lambda m: None)
        self.assertEqual(ask.call_count, 3)
        self.assertIn("Q2: 1 blocks", ask.call_args_list[2].args[1])
        self.assertEqual(out["errors"], [])

    def test_no_comparison_drops_checklists(self):
        from revintel import llm
        replies = [{"questions": [{"id": "Q1", "question": "q"}]}, self._spec()]
        with mock.patch.object(llm, "ask_json", side_effect=replies):
            out = Q.draft("acme_qa", "Acme", "questions", [], [], progress=lambda m: None)
        self.assertNotIn("compare", out["spec"])
        self.assertFalse(any(q.get("checklist") for q in out["spec"]["questions"]))
        self.assertEqual(out["errors"], [])

    def test_feedback_revises_without_new_research(self):
        from revintel import llm
        Q.save_json(os.path.join(self.tmp, "acme_qa_qa.json"), dict(copy.deepcopy(SPEC)))
        Q.save_json(os.path.join(self.tmp, "acme_qa_qa_research.json"), {"Q1": []})
        revised = self._spec(headline="Shorter")
        with mock.patch.object(llm, "ask_json", return_value=revised) as ask, \
                mock.patch.object(Q, "research", side_effect=AssertionError("no new research on a revise")):
            out = Q.draft("acme_qa", "Acme", "", ["Tableau Server", "Tableau Cloud"], ["Pat"],
                          feedback="Make it shorter", progress=lambda m: None)
        self.assertEqual(ask.call_count, 1)
        self.assertIn("Make it shorter", ask.call_args.args[1])
        self.assertEqual(out["spec"]["headline"], "Shorter")

    def test_empty_questions_stop(self):
        with self.assertRaises(SystemExit):
            Q.draft("acme_qa", "Acme", "  ", [], [], progress=lambda m: None)


class WebRoutesTest(unittest.TestCase):
    """The Customer Q&A routes in the Web UI (no jobs started)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web-ui"))
        import app as webapp
        cls.client = webapp.app.test_client()

    def test_page_and_bad_slug(self):
        self.assertEqual(self.client.get("/customer-qa").status_code, 200)
        self.assertEqual(self.client.get("/api/customer-qa/state?slug=../etc").status_code, 400)
        self.assertEqual(self.client.get("/api/customer-qa/file/x_qa/secrets").status_code, 404)

    def test_writes_need_confirmation(self):
        for action in ("publish", "remove"):
            r = self.client.post("/api/customer-qa/run", json={"action": action, "slug": "x_qa"})
            self.assertEqual(r.status_code, 400)
            self.assertIn("confirm", r.get_json()["error"])

    def test_bad_color_rejected(self):
        r = self.client.post("/api/customer-qa/brand-color", json={"slug": "x_qa", "primary": "green"})
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
