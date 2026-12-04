"""revintel.roll: future-dated rolls need --allow-future (no org: every call is mocked)."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

_DEMO = tempfile.mkdtemp(prefix="aio_roll_")
with open(os.path.join(_DEMO, "config.json"), "w") as fh:
    fh.write('{"ORG_ALIAS": "test-org", "SEGMENTS": {}}')
os.environ["REVINTEL_DEMO"] = _DEMO
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from revintel import roll  # noqa: E402


class Stop(Exception):
    pass


class FutureRollTest(unittest.TestCase):
    def future(self):
        return (date.today() + timedelta(days=6)).isoformat()

    def test_future_apply_is_refused_without_the_flag(self):
        with mock.patch.object(roll.A, "load_cp") as load:
            with self.assertRaises(SystemExit) as e:
                roll.run(apply=True, on=self.future())
        self.assertIn("--allow-future", str(e.exception))
        load.assert_not_called()   # stops before reading anything

    def test_allow_future_gets_past_the_guard(self):
        with mock.patch.object(roll.A, "load_cp", side_effect=Stop):
            with self.assertRaises(Stop):
                roll.run(apply=True, on=self.future(), allow_future=True)

    def test_a_future_dry_run_needs_no_flag(self):
        with mock.patch.object(roll.A, "load_cp", side_effect=Stop):
            with self.assertRaises(Stop):
                roll.run(apply=False, on=self.future())


if __name__ == "__main__":
    unittest.main()
