import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "web-ui"))
import demo_cleanup  # noqa: E402


class FreshCheckpoint(unittest.TestCase):
    def test_keeps_story_and_inputs_only(self):
        cp = {"story_config": {"a": 1}, "_build_inputs": {"company": "X"}, "company": "X", "stream_name": "s",
              "ingest_done": True, "dash_api": "d", "all_stream_names": ["s"], "data_app_next_done": True}
        out = demo_cleanup.fresh_checkpoint(cp)
        self.assertEqual(out["story_config"], {"a": 1})
        self.assertEqual(out["_build_inputs"], {"company": "X"})
        self.assertEqual(out["all_stream_names"], [])
        for gone in ("stream_name", "ingest_done", "dash_api", "data_app_next_done"):
            self.assertNotIn(gone, out)


class RemoveDataApps(unittest.TestCase):
    def test_only_platforms_with_a_checkpoint_are_removed(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "demos" / "d").mkdir(parents=True)
        (tmp / "demos" / "d" / "d_data_app_next.json").write_text("{}")
        with mock.patch.object(demo_cleanup, "PROJECT_ROOT", tmp), \
                mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stdout="Deleted data app X\n", stderr="")) as run:
            results = demo_cleanup.remove_data_apps("d")
        self.assertEqual(run.call_count, 1)
        self.assertIn("next", run.call_args[0][0])
        self.assertEqual(results, ["Tableau Next data app: Deleted data app X"])


if __name__ == "__main__":
    unittest.main()
