"""A change Claude wrote is kept until it's published, so a failed publish can be retried without Claude.

Seen 2026-12-07 (Brad): a 26-minute redesign failed at publish (MCP concurrent_request) and the
written change was thrown away. python3 -m unittest tests.test_data_app_pending -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dataapps import common as C  # noqa: E402

OLD = {"spec": {"v": 1}, "page": "old page", "summary": "s"}
NEW = {"spec": {"v": 2}, "page": "new page", "summary": "s2", "changes": "c", "label": "L"}


class PendingChange(unittest.TestCase):
    def test_same_request_on_same_app_reuses_it(self):
        cp = {"app": dict(OLD)}
        C.keep_pending(cp, "fb", NEW)
        self.assertEqual(C.pending_change(cp, "fb"), NEW)
        self.assertFalse(C.pending_drafted(cp))

    def test_other_request_does_not(self):
        cp = {"app": dict(OLD)}
        C.keep_pending(cp, "fb", NEW)
        self.assertIsNone(C.pending_change(cp, "other"))
        self.assertIn("pending", cp)          # still there for a retry

    def test_draft_written_then_publish_failed(self):
        cp = {"app": dict(OLD)}
        C.keep_pending(cp, "fb", NEW)
        cp["app"] = {k: NEW[k] for k in ("spec", "page", "summary", "changes")}   # what build records
        self.assertEqual(C.pending_change(cp, "fb"), NEW)
        self.assertTrue(C.pending_drafted(cp))

    def test_app_moved_on_drops_it(self):
        cp = {"app": dict(OLD)}
        C.keep_pending(cp, "fb", NEW)
        cp["app"] = {"spec": {"v": 9}, "page": "undone", "summary": "x"}
        self.assertIsNone(C.pending_change(cp, "fb"))
        self.assertNotIn("pending", cp)


if __name__ == "__main__":
    unittest.main()
