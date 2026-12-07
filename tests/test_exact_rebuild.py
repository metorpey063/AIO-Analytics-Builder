"""Existing Demo → Use rebuilds the same demo: the saved story and Build page inputs come back.

No org or Claude needed: python3 -m unittest tests.test_exact_rebuild -v
"""
import json
import shutil
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web-ui"))
sys.modules.setdefault("tableauserverclient", types.ModuleType("tableauserverclient"))

import builder  # noqa: E402

STORY = {"metric_config": [{"label": "Cost per AI Query"}], "dimensions": ["Region"],
         "signal_plan": {"culprit": {"dimension": "Region", "value": "EMEA"}}}


class RebuildConfig(unittest.TestCase):
    def setUp(self):
        self.slug = "zz_test_exact_rebuild"
        self.dir = ROOT / "demos" / self.slug
        self.dir.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, cp):
        (self.dir / f"{self.slug}_checkpoint.json").write_text(json.dumps(cp))

    def test_saved_inputs_come_back(self):
        inputs = {"company": "Acme", "demo_name": "ZZ Test Exact Rebuild", "outputs": {"pulse": True},
                  "data_app": {"platforms": ["cloud"], "brand": True}}
        self.write({"story_config": STORY, "_build_inputs": inputs, "build_date": "2026-12-07 14:57"})
        cfg = builder.rebuild_config(self.slug)
        self.assertEqual(cfg["story_config"], STORY)
        self.assertEqual(cfg["inputs"]["data_app"], inputs["data_app"])
        self.assertEqual(cfg["inputs"]["demo_name"], "ZZ Test Exact Rebuild")

    def test_older_demo_falls_back_and_keeps_its_folder(self):
        self.write({"story_config": STORY, "company": "Acme Corp", "_outputs": {"next": True},
                    "_next_profile_key": "aio_dev"})
        cfg = builder.rebuild_config(self.slug)
        self.assertEqual(cfg["inputs"]["outputs"], {"next": True})
        self.assertEqual(cfg["inputs"]["next_profile_key"], "aio_dev")
        # "Acme Corp" would build into demos/acme_corp, a new demo: the folder name is used instead
        self.assertEqual(builder.demo_slug(cfg["inputs"]["demo_name"]), self.slug)

    def test_no_saved_story(self):
        self.write({"company": "Acme"})
        self.assertIsNone(builder.rebuild_config(self.slug))
        self.assertIsNone(builder.rebuild_config("zz_no_such_demo"))

    def test_route_rejects_odd_slugs(self):
        import app as W
        c = W.app.test_client()
        self.assertEqual(c.get("/api/demos/..%2Fconfig/rebuild").status_code, 404)
        self.write({"story_config": STORY, "company": "Acme"})
        j = c.get(f"/api/demos/{self.slug}/rebuild").get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["story_config"]["signal_plan"], STORY["signal_plan"])


if __name__ == "__main__":
    unittest.main()
