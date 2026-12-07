"""Story generation survives one JSON syntax slip from Claude (2026-12-07: "Expecting ',' delimiter: line 121").

No Claude or network needed: python3 -m unittest tests.test_story_json -v
"""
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

BROKEN = '{\n  "suggestions": {"audience": "VPs of BI"}\n  "story_summary": "Usage is "flat" in EMEA"\n}'
GOOD = '{"suggestions": {"audience": "VPs of BI"}, "story_summary": "Usage is \\"flat\\" in EMEA"}'


class StoryJson(unittest.TestCase):
    def test_valid_reply_needs_no_fix(self):
        fix = mock.Mock()
        self.assertEqual(builder._parse_story_json("Here you go:\n" + GOOD, fix)["suggestions"]["audience"], "VPs of BI")
        fix.assert_not_called()

    def test_one_slip_is_fixed_once(self):
        fix = mock.Mock(return_value="```json\n" + GOOD + "\n```")
        out = builder._parse_story_json(BROKEN, fix)
        self.assertEqual(out["story_summary"], 'Usage is "flat" in EMEA')
        fix.assert_called_once()
        prompt = fix.call_args[0][0]
        self.assertIn("Expecting ',' delimiter", prompt)
        self.assertIn('"story_summary"', prompt)

    def test_still_broken_gives_a_clear_error(self):
        with self.assertRaises(RuntimeError) as cm:
            builder._parse_story_json(BROKEN, mock.Mock(return_value=BROKEN))
        self.assertIn("Generate Story again", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
