import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "web-ui"))
import assistant  # noqa: E402
import assistant_actions as aa  # noqa: E402


class Ctx:
    def __init__(self, demos_dir, busy=()):
        self.demos_dir, self.busy, self.posts = Path(demos_dir), list(busy), []

    def post(self, path, payload=None):
        self.posts.append((path, payload))
        return 200, {"ok": True, "message": "ok"}

    def running_jobs(self):
        return self.busy

    def start_job(self, label, fn):
        fn()

    def rebuild_config(self, slug):
        return {"inputs": {"company": "Acme", "demo_name": "acme"}, "story_config": {"metric_config": [1]}}


def demo(cp=None):
    tmp = Path(tempfile.mkdtemp())
    d = tmp / "acme"
    d.mkdir()
    (d / "acme_checkpoint.json").write_text(json.dumps(cp or {"all_dash_apis": ["d1"], "all_stream_names": ["s"], "ingest_done": True,
                                                              "story_config": {"x": 1}}))
    return tmp


class Propose(unittest.TestCase):
    def test_proposal_runs_nothing(self):
        ctx = Ctx(demo())
        card = aa.propose("retry_concierge", {"slug": "acme"}, "no answers captured", ctx)
        self.assertEqual(card["state"], "waiting")
        self.assertEqual(ctx.posts, [])

    def test_confirm_runs_once(self):
        ctx = Ctx(demo())
        pid = aa.propose("retry_concierge", {"slug": "acme"}, "r", ctx)["id"]
        done = aa.confirm(pid, ctx)
        self.assertEqual(done["state"], "done")
        self.assertEqual(ctx.posts, [("/api/demos/acme/concierge", None)])
        with self.assertRaises(ValueError):
            aa.confirm(pid, ctx)

    def test_cancelled_cannot_be_confirmed(self):
        ctx = Ctx(demo())
        pid = aa.propose("retake_pictures", {"slug": "acme"}, "r", ctx)["id"]
        aa.cancel(pid)
        with self.assertRaises(ValueError):
            aa.confirm(pid, ctx)
        self.assertEqual(ctx.posts, [])

    def test_unknown_action_bad_slug_and_traversal(self):
        ctx = Ctx(demo())
        for action, args in (("rm_rf", {}), ("retry_concierge", {"slug": "nope"}), ("retry_concierge", {"slug": "../acme"})):
            with self.assertRaises(ValueError):
                aa.propose(action, args, "r", ctx)

    def test_refused_while_a_job_runs(self):
        with self.assertRaises(ValueError):
            aa.propose("clean_rebuild", {"slug": "acme"}, "r", Ctx(demo(), busy=["build Acme"]))

    def test_clean_rebuild_card_lists_what_goes_and_posts_fresh(self):
        ctx = Ctx(demo())
        card = aa.propose("clean_rebuild", {"slug": "acme"}, "stale rows", ctx)
        self.assertIn("1 dashboard", card["what"])
        self.assertIn("data stream (with its rows)", card["what"])
        aa.confirm(card["id"], ctx)
        path, payload = ctx.posts[0]
        self.assertEqual(path, "/api/build/start")
        self.assertTrue(payload["fresh_rebuild"])

    def test_reset_phases_whitelist_and_backup(self):
        tmp = demo()
        ctx = Ctx(tmp)
        with self.assertRaises(ValueError):
            aa.propose("reset_phases", {"slug": "acme", "phases": ["story_config"]}, "r", ctx)
        pid = aa.propose("reset_phases", {"slug": "acme", "phases": ["ingest_done"]}, "r", ctx)["id"]
        self.assertEqual(aa.confirm(pid, ctx)["state"], "done")
        cp = json.loads((tmp / "acme" / "acme_checkpoint.json").read_text())
        self.assertNotIn("ingest_done", cp)
        self.assertIn("story_config", cp)
        self.assertTrue(list((tmp / "acme").glob("acme_checkpoint.json.bak-*")))

    def test_restart_runs_in_the_confirm_call(self):
        ctx = Ctx(demo())
        pid = aa.propose("restart_server", {}, "code changed", ctx)["id"]
        self.assertEqual(aa.confirm(pid, ctx)["state"], "done")
        self.assertEqual(ctx.posts[0][0], "/api/restart")


class ModelSide(unittest.TestCase):
    def test_model_is_told_nothing_ran(self):
        ctx = Ctx(demo())
        text, card = assistant.propose({"action": "retry_concierge", "slug": "acme", "reason": "r"},
                                       {"propose": lambda a, g, r: aa.propose(a, g, r, ctx)})
        self.assertIn("NOTHING HAS RUN", text)
        self.assertEqual(card["state"], "waiting")

    def test_a_refused_proposal_goes_back_to_the_model(self):
        ctx = Ctx(demo())
        text, card = assistant.propose({"action": "delete_everything", "reason": "r"},
                                       {"propose": lambda a, g, r: aa.propose(a, g, r, ctx)})
        self.assertTrue(text.startswith("Not proposed"))
        self.assertIsNone(card)


if __name__ == "__main__":
    unittest.main()


class DataAppFileView(unittest.TestCase):
    def test_current_page_is_shown_whole_and_history_only_counted(self):
        # SNHU, 2026-12-17: raw, the 24K clip cut the page and the model reasoned from older versions in history
        page = "export default function App() {}\n" + "// line\n" * 1500 + "<DataTable queryId='t' />"
        cp = {"app_name": "AIO_x", "deployed_name": "AIO_x_ab12", "revision": 11,
              "app": {"page": page, "spec": {"data": {"queries": [{"id": "t", "query": {"query": {
                  "fields": [{"alias": "team"}, {"alias": "ret"}]}}}]}}},
              "history": [{"page": "<QueryBoundary queryId='old'>" + "x" * 40000}] * 3}
        tmp = Path(tempfile.mkdtemp())
        (tmp / "x").mkdir()
        (tmp / "x" / "x_data_app_next.json").write_text(json.dumps(cp))
        old, assistant.DEMOS = assistant.DEMOS, tmp
        try:
            out = assistant.read_demo_file("x/x_data_app_next.json")
        finally:
            assistant.DEMOS = old
        self.assertIn("<DataTable queryId='t' />", out)
        self.assertIn("- t: team, ret", out)
        self.assertIn('"earlier_versions_kept": 3', out)
        self.assertNotIn("QueryBoundary", out)
        self.assertNotIn("truncated", out)
