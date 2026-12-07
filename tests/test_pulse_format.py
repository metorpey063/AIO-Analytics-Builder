"""Pulse metrics get their number format: percent for 0-1 rates, currency for money (verified on Tableau Cloud
2026-12-07: NUMBER_FORMAT_TYPE_PERCENT shows a stored 0.85 as 84.52%). No Tableau needed:
python3 -m unittest tests.test_pulse_format -v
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


class PulseFormat(unittest.TestCase):
    def test_formats(self):
        f = builder.pulse_number_format
        self.assertEqual(f({"label": "Guest Satisfaction", "agg": "Average", "base_range": [0.8, 0.9]}), "NUMBER_FORMAT_TYPE_PERCENT")
        self.assertEqual(f({"label": "Cost per AI Query", "unit": "currency"}), "NUMBER_FORMAT_TYPE_CURRENCY")
        self.assertEqual(f({"label": "Revenue", "number_format": "Currency", "agg": "Sum"}), "NUMBER_FORMAT_TYPE_CURRENCY")
        self.assertEqual(f({"label": "Days Until Renewal", "agg": "Average", "base_range": [25, 60]}), "NUMBER_FORMAT_TYPE_NUMBER")
        self.assertEqual(f({"label": "Tickets", "agg": "Sum", "base_range": [100, 500]}), "NUMBER_FORMAT_TYPE_NUMBER")

    def test_never_the_rejected_name(self):
        self.assertNotIn("PERCENTAGE", builder.pulse_number_format({"unit": "percent"}))


if __name__ == "__main__":
    unittest.main()
