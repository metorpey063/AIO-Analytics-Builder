import unittest

import walkthrough_tips as wt


class TestSpeakable(unittest.TestCase):
    def test_clean_line(self):
        self.assertEqual(wt.speakable_problems("Northeast is down. That's where we look first."), [])

    def test_long_line(self):
        self.assertTrue(any("words" in p for p in wt.speakable_problems("word " * 70)))

    def test_money_date_and_acronym(self):
        probs = " ".join(wt.speakable_problems("The $250K gap since 11/6 hit the IRC team."))
        self.assertIn("$250K", probs)
        self.assertIn("11/6", probs)
        self.assertIn("IRC", probs)

    def test_allowed_acronym_and_html(self):
        self.assertEqual(wt.speakable_problems("<b>Our AI</b> reads the CRM data."), [])

    def test_symbols(self):
        self.assertTrue(wt.speakable_problems("Sales & marketing (both teams)"))


class TestExtras(unittest.TestCase):
    def test_pulse_and_concierge_titles(self):
        for title in ("Opening — Surface Level", "Drill 1 — Region", "Root Cause — X", "Leading Indicator — Y",
                      "Counter-Trend", "At-Risk Identification — Z", "Action / Summary"):
            self.assertIn("Before you start:", wt.extras_html(title, "pulse"), title)
        for title in ("Opening", "Drill — Region", "Root Cause — X", "Counter-Trend", "At Risk"):
            self.assertIn("If it doesn't show:", wt.extras_html(title, "next"), title)

    def test_unknown_title_adds_nothing(self):
        self.assertEqual(wt.extras_html("Something else", "pulse"), "")

    def test_arc_and_tips(self):
        self.assertIn("minutes", wt.arc_html(8))
        self.assertEqual(wt.tips_html()[0], "<h1>Presenter Tips</h1>")


if __name__ == "__main__":
    unittest.main()
