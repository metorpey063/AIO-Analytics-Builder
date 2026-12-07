"""The Pulse workbook finds its datasource on any site size, and a rebuild keeps the previous build log.

Seen 2026-12-07 (TransPerfect): the site had 376 datasources, `datasources.get()` returned the first 100, the
lookup raised "not found" and the Tableau dashboard was skipped; the rebuild then overwrote the log that said so.
No Tableau needed: python3 -m unittest tests.test_pulse_workbook_lookup -v
"""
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

import twb_builder  # noqa: E402


class DatasourceLookup(unittest.TestCase):
    def test_by_id_never_lists(self):
        server = mock.Mock()
        server.datasources.get_by_id.return_value = types.SimpleNamespace(content_url="Transperfect_1796")
        self.assertEqual(twb_builder.get_datasource_content_url("Transperfect", "p", server, "ds-1"), "Transperfect_1796")
        server.datasources.get.assert_not_called()

    def test_by_name_reads_every_page(self):
        far = types.SimpleNamespace(name="Transperfect", project_id="p", content_url="Transperfect_1796")
        others = [types.SimpleNamespace(name="Transperfect", project_id="other", content_url="x")] * 150
        tsc = mock.Mock()
        tsc.Pager.return_value = iter(others + [far])
        with mock.patch.object(twb_builder, "TSC", tsc):
            self.assertEqual(twb_builder.get_datasource_content_url("Transperfect", "p", mock.Mock()), "Transperfect_1796")
        tsc.Pager.assert_called_once()


class BuildLogKept(unittest.TestCase):
    def test_previous_log_is_kept(self):
        sys.modules.setdefault("tableauserverclient", types.ModuleType("tableauserverclient"))
        import builder
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "acme_build.log")
        Path(path).write_text("first run: Pulse Dashboard skipped: not found\n")
        builder.start_build_log(None, path, "=== second run ===\n")
        self.assertEqual(Path(path).read_text(), "=== second run ===\n")
        self.assertIn("Pulse Dashboard skipped", Path(tmp, "acme_build.prev.log").read_text())


if __name__ == "__main__":
    unittest.main()
