"""The Build page's Data App output and customer branding.

No org, network or Claude needed: python3 -m unittest tests.test_data_app_build_output -v
"""
import io
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web-ui"))
sys.modules.setdefault("tableauserverclient", types.ModuleType("tableauserverclient"))

from dataapps import common as C, next as nxt  # noqa: E402
from tests.test_dataapps import GOOD_PAGE, PROF, spec  # noqa: E402

BRAND = {"company": "Virgin Voyages", "primary": "#F40011", "palette": ["#CC0000"], "fonts": [],
         "font_stack": "-apple-system, sans-serif", "logo_file": "data_app_logo.svg"}


class Branding(unittest.TestCase):
    def setUp(self):
        self.slug = "zz_test_brand_unit"
        self.dir = ROOT / "demos" / self.slug
        self.dir.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_brief_and_module_with_logo(self):
        (self.dir / "data_app_logo.svg").write_text("<svg/>")
        nxt_brief = C.brand_brief(BRAND, "next", self.slug)
        self.assertIn("accent: '#F40011'", nxt_brief)
        self.assertIn("import { LOGO, BRAND_FONT } from '../brand'", nxt_brief)
        self.assertIn("show the logo", nxt_brief)
        cloud_brief = C.brand_brief(BRAND, "cloud", self.slug)
        self.assertIn("logo: 'src/logo.svg'", cloud_brief)
        self.assertIn("font: ", cloud_brief)
        mod = C.brand_module(BRAND, self.slug)
        self.assertIn('LOGO = "data:image/svg+xml;base64,', mod)
        self.assertIn('BRAND_FONT = "-apple-system, sans-serif"', mod)

    def test_colors_only(self):
        b = dict(BRAND, logo_file="")
        self.assertIn("LOGO is an empty string", C.brand_brief(b, "next", self.slug))
        self.assertNotIn("logo:", C.brand_brief(b, "cloud", self.slug))
        self.assertIn('LOGO = ""', C.brand_module(b, self.slug))
        self.assertEqual(C.brand_brief(None, "next", self.slug), "")

    def test_site_unreadable_falls_back_to_story_colors(self):
        with mock.patch("customer_qa.brand", side_effect=OSError("timed out")):
            b = C.customer_brand(self.slug, "VV", "https://x.example", fallback={"primary": "#123456"}, log=lambda m: None)
        self.assertEqual(b["primary"], "#123456")
        with mock.patch("customer_qa.brand", side_effect=OSError("timed out")):
            self.assertIsNone(C.customer_brand(self.slug, "VV", "https://x.example", log=lambda m: None))

    def test_brand_import_allowed_only_when_branded(self):
        page = "import { LOGO, BRAND_FONT } from '../brand';\n" + GOOD_PAGE
        with mock.patch.object(nxt, "run_query", return_value=([{"x": 1}], None, [])):
            plain = nxt.check_app(None, PROF, spec("kpi", "trend"), page, "AIO_vv_demo")[0]
            branded = nxt.check_app(None, PROF, spec("kpi", "trend"), page, "AIO_vv_demo", brand=True)[0]
        self.assertTrue(any("../brand" in p for p in plain))
        self.assertEqual(branded, [])


class BuildPageOptions(unittest.TestCase):
    def test_options_checked(self):
        import app as W
        self.assertIsNone(W._build_data_app_options(None))
        self.assertIsNone(W._build_data_app_options({"platforms": ["tableau"]}))
        o = W._build_data_app_options({"platforms": ["next", "x", "cloud"], "brand": 1, "website": " https://vv.com ",
                                       "look": "dark", "design": [{"question": "Theme?", "answer": "Dark"}]})
        self.assertEqual(o["platforms"], ["next", "cloud"])
        self.assertTrue(o["brand"])
        self.assertEqual(o["website"], "https://vv.com")
        self.assertIn("Theme: Dark", o["ask"])
        self.assertIn("dark", o["ask"])


class BuildPhase(unittest.TestCase):
    def setUp(self):
        import builder
        self.b = builder
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.msgs = []
        self.prog = mock.patch.object(builder, "progress", lambda q, stage, msg, pct: self.msgs.append((stage, msg)))
        self.prog.start(); self.addCleanup(self.prog.stop)
        self.cp = {"sdm_api": "S", "ws_api": "W", "_next_profile_key": "aio_dev", "pulse_datasource_id": "D",
                   "pulse_project_id": "P", "_pulse_profile_key": "tc"}

    def test_targets_follow_what_was_built(self):
        t = self.b.data_app_targets(self.cp, {"platforms": ["next", "cloud"]})
        self.assertEqual(t, [("next", "aio_dev", "S", "W"), ("cloud", "tc", "D", "P")])
        self.assertEqual(self.b.data_app_targets({"sdm_api": "S", "ws_api": "W"}, {"platforms": ["cloud"]}), [])

    def run_phase(self, rc, out="[author] done\nRESULT {}\n"):
        calls = []
        class P:
            def __init__(s, cmd, **kw):
                calls.append(cmd); s.stdout = io.StringIO(out); s.returncode = rc
            def wait(s):
                return rc
        with mock.patch("subprocess.Popen", P):
            self.b.data_app_build("zz", self.tmp, self.cp, {"data_app": {"platforms": ["next"], "ask": "lead with risk",
                                                                          "brand": True, "website": "https://vv.com"}}, None)
        return calls

    def test_success_marks_done_and_passes_brand(self):
        calls = self.run_phase(0)
        cmd = calls[0]
        self.assertEqual(cmd[cmd.index("--source") + 1], "S")
        self.assertEqual(cmd[cmd.index("--brand") + 1], "https://vv.com")
        self.assertEqual(cmd[cmd.index("--ask") + 1], "lead with risk")
        self.assertTrue(self.cp["data_app_next_done"])
        self.assertEqual(self.run_phase(0), [])   # done: not built again

    def test_failure_does_not_fail_the_build(self):
        self.run_phase(1, out="Couldn't create the data app: boom\n")
        self.assertNotIn("data_app_next_done", self.cp)
        self.assertIn("boom", self.cp["data_app_warning"])
        self.assertTrue(any(stage == "warn" for stage, _ in self.msgs))


if __name__ == "__main__":
    unittest.main()


class KpiRateFormat(unittest.TestCase):
    """A 0-1 rate KPI with no format showed 0.86 (VV Next app, 2026-12-07): the check asks for one."""

    def problems(self, tile, value):
        page = GOOD_PAGE.replace('<KpiTile queryId="kpi" label="X" trendQueryId="trend" />', tile)
        with mock.patch.object(nxt, "run_query", return_value=([{"x": value}], None, [])):
            return [p for p in nxt.check_app(None, PROF, spec("kpi", "trend"), page, "AIO_vv_demo")[0] if "KpiTile" in p]

    def test_rate_without_format_is_flagged(self):
        got = self.problems('<KpiTile queryId="kpi" label="CSAT" trendQueryId="trend" />', 0.86)
        self.assertEqual(len(got), 1)
        self.assertIn("0.86", got[0])

    def test_rate_with_format_passes(self):
        tile = '<KpiTile queryId="kpi" label="CSAT" trendQueryId="trend" format={(v) => `${(v * 100).toFixed(1)}%`} />'
        self.assertEqual(self.problems(tile, 0.86), [])

    def test_other_values_pass(self):
        self.assertEqual(self.problems('<KpiTile queryId="kpi" label="Minutes" trendQueryId="trend" />', 12.8), [])
        self.assertEqual(self.problems('<KpiTile queryId="kpi" label="Count" trendQueryId="trend" />', 1), [])
