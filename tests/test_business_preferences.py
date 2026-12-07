"""Business preferences (Tableau Next SDM and the Tableau Cloud workbook file) say what the story says.

No org needed: python3 -m unittest tests.test_business_preferences -v
"""
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web-ui"))
sys.modules.setdefault("tableauserverclient", types.ModuleType("tableauserverclient"))

import builder  # noqa: E402

METRICS = [{"label": "Guest Satisfaction Score", "sentiment": "up_is_good"},
           {"label": "First-Contact Resolution", "sentiment": "up_is_good"},
           {"label": "Avg Response Time (Min)", "sentiment": "up_is_bad"},
           {"label": "Onboard Spend Index", "sentiment": "up_is_good"}]
STORY = {"dimensions": ["Sailing Region", "Service Area"],
         "company_overview": "Virgin Voyages is an adults-only cruise line. It sails four ships.",
         "signal_plan": {"counter_trend_metric": "Onboard Spend Index"}}


class BusinessPreferences(unittest.TestCase):
    def text(self, **kw):
        return builder.generate_business_preferences("Virgin Voyages", STORY, METRICS, {}, **kw)

    def test_counter_trend_is_the_storys(self):
        t = self.text()
        self.assertIn("# Onboard Spend Index trends in the opposite direction", t)
        self.assertNotIn("# Guest Satisfaction Score trends in the opposite direction", t)

    def test_no_counter_trend_line_without_a_plan(self):
        t = builder.generate_business_preferences("VV", dict(STORY, signal_plan={}), METRICS, {})
        self.assertNotIn("opposite direction", t)

    def test_worst_first_follows_the_lead_metric(self):
        self.assertIn("sort by Guest Satisfaction Score ascending — worst first", self.text())
        bad_lead = [dict(METRICS[2])] + METRICS[:2]
        t = builder.generate_business_preferences("VV", STORY, bad_lead, {})
        self.assertIn("sort by Avg Response Time (Min) descending — worst first", t)

    def test_company_named_once(self):
        t = self.text()
        self.assertIn("# Virgin Voyages is an adults-only cruise line.", t)
        self.assertNotIn("is virgin Voyages", t)

    def test_workbook_file_has_no_answer_style_and_fits_the_limits(self):
        t = builder.workbook_business_preferences("Virgin Voyages", STORY, METRICS, {})
        self.assertNotIn("lead with the answer", t)
        self.assertIn("lead with the answer", self.text())          # Concierge keeps it
        self.assertTrue(all(line.startswith("# ") for line in t.strip().split("\n")))
        many = {"Sailing Region": ["x" * 900] * 8, "Service Area": ["y" * 900] * 8}
        big = builder.workbook_business_preferences("VV", STORY, METRICS, many)
        self.assertLessEqual(len(big), builder.WORKBOOK_BP_MAX_CHARS + 1)
        self.assertLessEqual(big.count("\n"), builder.WORKBOOK_BP_MAX_PREFS)


if __name__ == "__main__":
    unittest.main()
