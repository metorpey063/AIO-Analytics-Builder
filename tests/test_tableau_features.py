"""org_bootstrap.ensure_tableau_features: the list, the platform check and the never-raises contract (no org, no browser)."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import org_bootstrap as ob  # noqa: E402


class TableauFeaturesTest(unittest.TestCase):
    def test_data_apps_is_left_to_the_se(self):
        self.assertNotIn("Data Apps (Beta)", ob.TABLEAU_FEATURES)
        self.assertIn("Data Apps (Beta)", ob.TABLEAU_MANUAL)

    def test_credit_and_off_features_are_not_turned_on(self):
        for f in ("Tableau Next Thumbnails", "Org Hierarchies", "Autonomous Insights", "Predictive Insights",
                  "Discover Tableau Next in Object Home Pages (Beta)"):
            self.assertNotIn(f, ob.TABLEAU_FEATURES)
            self.assertIn(f, ob._ALL_TOGGLES)   # still matched on the page, so rows aren't mislabelled

    def test_no_duplicates(self):
        self.assertEqual(len(ob._ALL_TOGGLES), len(set(ob._ALL_TOGGLES)))

    def test_tableau_next_off_is_turned_on_first(self):
        with mock.patch.object(ob, "_tableau_platform_on", return_value=False), \
                mock.patch.object(ob, "_enable_tableau_next", return_value={"Enable Tableau Next": {"status": "turned_on"}}) as enable, \
                mock.patch.object(ob, "_click_toggles", return_value={"Maps": {"status": "already_on"}}) as clicks:
            out = ob.ensure_tableau_features("some-org")
        enable.assert_called_once()
        clicks.assert_called_once()
        self.assertEqual(out["Enable Tableau Next"]["status"], "turned_on")
        self.assertIn("Maps", out)

    def test_a_failed_enable_stops_before_the_features(self):
        failed = {"Enable Tableau Next": {"status": "failed", "error": "no toggle"}}
        with mock.patch.object(ob, "_tableau_platform_on", return_value=False), \
                mock.patch.object(ob, "_enable_tableau_next", return_value=failed), \
                mock.patch.object(ob, "_click_toggles") as clicks:
            out = ob.ensure_tableau_features("some-org")
        clicks.assert_not_called()
        self.assertEqual(out, failed)

    def test_dry_run_never_clicks(self):
        with mock.patch.object(ob, "_tableau_platform_on", return_value=False), \
                mock.patch.object(ob, "_enable_tableau_next") as enable:
            out = ob.ensure_tableau_features("some-org", dry_run=True)
        enable.assert_not_called()
        self.assertEqual(out["Enable Tableau Next"]["status"], "would_turn_on")

    def test_never_raises(self):
        with mock.patch.object(ob, "_tableau_platform_on", side_effect=RuntimeError("sf failed")):
            out = ob.ensure_tableau_features("some-org")
        self.assertEqual(out["_all"]["status"], "failed")
        self.assertIn("sf failed", out["_all"]["error"])


if __name__ == "__main__":
    unittest.main()
