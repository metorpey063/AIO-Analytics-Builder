"""revintel lifecycle: the Account Lifecycle dashboard's wording and wiring (no org)."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import revintel_demo  # noqa: E402,F401  (one shared demo config for every revintel test; see the module)

from revintel import lifecycle as L  # noqa: E402


class TimingTest(unittest.TestCase):
    def test_each_alert_says_its_clock_in_words(self):
        self.assertEqual(L._timing("F_Starting", 5), "Starts in 5 days")
        self.assertEqual(L._timing("F_Starting", 0), "Starts today")
        self.assertEqual(L._timing("F_Unsigned", -64), "Waiting 64 days")
        self.assertEqual(L._timing("F_Stale", -100), "Sent 100 days ago")
        self.assertEqual(L._timing("F_Stale", -150), "Sent 5 months ago")
        self.assertEqual(L._timing("F_NoActivity", ""), "Never touched")
        self.assertEqual(L._timing("F_Expiring", 1), "Ends in 1 day")
        self.assertEqual(L._timing(None, 10), "")

    def test_every_alert_has_a_signal_and_a_tile(self):
        self.assertEqual(set(L.SIGNAL), set(L.FLAGS))
        self.assertEqual({t[0] for t in L.TILES}, set(L.FLAGS))


class DashboardTest(unittest.TestCase):
    """CRMA saves a dashboard with a broken reference and shows the error only when it's opened."""

    @classmethod
    def setUpClass(cls):
        cls.state = L.dashboard_state()

    def test_every_layout_entry_is_a_widget(self):
        names = [w["name"] for w in self.state["gridLayouts"][0]["pages"][0]["widgets"]]
        self.assertEqual(sorted(names), sorted(self.state["widgets"]))

    def test_every_binding_reads_a_field_its_step_returns(self):
        steps = self.state["steps"]
        found = 0
        text = str(self.state["widgets"]) + str(self.state["gridLayouts"])
        for step, field in re.findall(r'cell\((\w+)\.result, 0, "(\w+)"\)', text):
            self.assertIn(step, steps)
            self.assertIn(f"as '{field}'", steps[step]["query"], f"{step} doesn't return {field}")
            found += 1
        self.assertGreater(found, 10)
        for w in self.state["widgets"].values():
            for v in (w["parameters"].get("content", {}).get("values") or {}).values():
                self.assertIn(f"as '{v['field']}'", steps[v["step"]]["query"])

    def test_charts_and_tables_use_existing_steps(self):
        for w in self.state["widgets"].values():
            if w["type"] in ("chart", "table"):
                self.assertIn(w["parameters"]["step"], self.state["steps"])

    def test_the_chart_splits_on_the_coloured_dataset_field(self):
        chart = self.state["widgets"]["coming"]["parameters"]
        self.assertEqual(chart["columnMap"]["split"], ["Milestone"])
        self.assertIn("Milestone", L.COLS)


if __name__ == "__main__":
    unittest.main()
