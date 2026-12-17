import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "web-ui"))
import diagnose  # noqa: E402


def make_demo(cp, log=None, extra=None):
    tmp = Path(tempfile.mkdtemp())
    d = tmp / "acme"
    d.mkdir()
    (d / "acme_checkpoint.json").write_text(json.dumps(cp))
    if log is not None:
        (d / "acme_build.log").write_text(log)
    for name, data in (extra or {}).items():
        (d / name).write_text(json.dumps(data))
    return tmp


STORY = {"dimensions": ["A", "B", "C", "D"],
         "dimension_values": {"A": list("12345"), "B": list("1234"), "C": list("123"), "D": list("1234")},
         "metric_config": [{"label": "M"}]}


class OfflineDiagnosis(unittest.TestCase):
    def test_reported_build_is_explained_by_facts(self):
        cp = {"company": "Acme", "build_type": "next", "_outputs": {"next": True, "pulse": True},
              "story_config": STORY, "_build_inputs": {"advanced": {"grain": "daily", "history_months": 24}},
              "ingest_done": True, "ingest_state": "InProgress", "ingest_job_id": "j1", "sdm_api": "S", "pulse_def_ids": ["d"],
              "pulse_discover_results": []}
        log = "Generated 350880 rows, 9 columns\nPulse is still processing the new metrics… waiting\nConcierge 504 Gateway Timeout\n"
        tmp = make_demo(cp, log, {"acme_data_app_next.json": {"app_name": "AIO_x", "revision": 3}})
        out = diagnose.diagnose_build("acme", tmp)
        self.assertIn("daily grain, 240 dimension combinations", out)
        self.assertIn("LARGE DATA SET", out)
        self.assertIn("'InProgress' when last checked", out)
        self.assertIn("no AI answers were captured", out)
        self.assertIn("No Concierge answers", out)
        self.assertIn("designed and checked while the data was still loading", out)
        self.assertIn("NO \"Build complete\" line", out)
        self.assertIn("504 Gateway Timeout", out)

    def test_clean_build_has_no_findings(self):
        cp = {"company": "Acme", "build_type": "next", "_outputs": {"next": True}, "story_config": {**STORY, "dimensions": ["A"]},
              "_build_inputs": {"advanced": {"grain": "monthly"}}, "ingest_done": True, "ingest_state": "JobComplete",
              "streams_done": True, "sdm_api": "S", "concierge_results": [{"q": 1}], "sdm_done": True}
        out = diagnose.diagnose_build("acme", make_demo(cp, "Build complete! Demo saved\n"))
        self.assertIn("Nothing wrong in the checkpoint or log", out)

    def test_describe_it_data_is_sized_by_rows_sent(self):
        # SNHU, 2026-12-17: 7 dims x many values read as ~1.4M rows; the event-level data was 58,487
        big = {"dimensions": list("ABCDEF"), "dimension_values": {d: list("1234567") for d in "ABCDEF"},
               "metric_config": [{"label": "M"}]}
        cp = {"company": "Acme", "_outputs": {"data_app": True}, "story_config": big, "data_app_scenario": {"title": "x"},
              "rows_sent": 58487, "sdm_api": "S", "ingest_done": True, "ingest_state": "JobComplete"}
        out = diagnose.diagnose_build("acme", make_demo(cp))
        self.assertIn("event-level (Describe it), 58,487 rows", out)
        self.assertNotIn("LARGE DATA SET", out)
        self.assertNotIn("No Concierge answers", out)

    def test_failed_validation_lines_become_findings(self):
        cp = {"company": "Acme", "build_type": "next", "_outputs": {"next": True}, "ingest_done": True, "ingest_state": "JobComplete"}
        out = diagnose.diagnose_build("acme", make_demo(cp, "[validate] ✗ SDM query returned 0 rows\nBuild complete!\n"))
        self.assertIn("The build's own check failed: [validate] ✗ SDM query returned 0 rows", out)

    def test_bad_slug_and_missing_demo(self):
        with self.assertRaises(ValueError):
            diagnose.diagnose_build("../etc", Path(tempfile.mkdtemp()))
        with self.assertRaises(ValueError):
            diagnose.diagnose_build("nope", Path(tempfile.mkdtemp()))


class FakeHttp:
    def __init__(self, job_state, rows, missing=()):
        self.job_state, self.rows, self.missing = job_state, rows, missing

    def _r(self, ok, body):
        return type("R", (), {"ok": ok, "status_code": 200 if ok else 404, "text": "", "json": lambda s: body})()

    def get(self, url, headers=None, timeout=None, **kw):
        if "/ingest/jobs/" in url:
            return self._r(True, {"state": self.job_state})
        return self._r(not any(m in url for m in self.missing), {})

    def post(self, url, headers=None, json=None, timeout=None):
        return self._r(True, {"data": [[self.rows]]})


class OrgCheck(unittest.TestCase):
    CP = {"stream_name": "s", "dlo_name": "dlo__dll", "ingest_job_id": "j1", "rows_sent": 50000, "sdm_api": "S",
          "all_dash_apis": ["dash1"], "viz_apis": ["v1", "v2"]}
    CONN = staticmethod(lambda cp: ("t", "https://org", "d", "dc.example", {}, {}))

    def run_check(self, http):
        return diagnose.check_demo_in_org("acme", make_demo(self.CP), http=http, connection=self.CONN)

    def test_stale_rows_are_named(self):
        out = self.run_check(FakeHttp("JobComplete", 350880))
        self.assertIn("350,880 rows (this build sent 50,000)", out)
        self.assertIn("STALE ROWS", out)

    def test_running_load_and_missing_assets(self):
        out = self.run_check(FakeHttp("InProgress", 100, missing=("visualizations/v2",)))
        self.assertIn("still InProgress", out)
        self.assertIn("Visualizations: 1/2 exist", out)
        self.assertIn("v2", out)

    def test_matching_org_has_no_findings(self):
        out = self.run_check(FakeHttp("JobComplete", 50000))
        self.assertIn("The org matches the checkpoint", out)

    def test_signin_failure_is_reported_not_raised(self):
        def boom(cp):
            raise RuntimeError("refresh token expired")
        out = diagnose.check_demo_in_org("acme", make_demo(self.CP), http=FakeHttp("x", 1), connection=boom)
        self.assertIn("Couldn't sign in", out)


if __name__ == "__main__":
    unittest.main()


class Bundle(unittest.TestCase):
    def test_bundle_masks_secrets_and_holds_the_facts(self):
        import io
        import zipfile
        cp = {"company": "Acme", "build_type": "next", "_outputs": {"next": True}, "ingest_done": True, "ingest_state": "JobComplete",
              "refresh_token": "5AepABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", "_token_cache": {"access_token": "00Dxx0000012345!AQEAQabcdefghijklmnopqrstuvwxyz"},
              "note": "ok sk-ant-oat01-abcdefghijklmnop", "big": "x" * 9000}
        log = "[ingest] Authorization: Bearer abcdefghijklmnop1234567890\nBuild complete!\n"
        tmp = make_demo(cp, log)
        z = zipfile.ZipFile(io.BytesIO(diagnose.build_bundle("acme", tmp, jobs_text="job 1", connections_text="x (pat_secret: abc)")))
        names = z.namelist()
        self.assertIn("acme_diagnostics/diagnosis.txt", names)
        self.assertIn("acme_diagnostics/demo/acme_checkpoint.json", names)
        everything = "\n".join(z.read(n).decode() for n in names)
        for secret in ("5AepABCDEF", "00Dxx0000012345", "sk-ant-oat01", "abcdefghijklmnop1234567890", "pat_secret: abc"):
            self.assertNotIn(secret, everything)
        self.assertIn("more characters", everything)
        self.assertIn('"company": "Acme"', everything)

    def test_bundle_holds_the_whole_data_app_page(self):
        import io
        import zipfile
        page = "export default function App() {}\n" + "// x\n" * 3000 + "<Query id=\"end\" />\nsk-ant-oat01-abcdefghijklmnop"
        tmp = make_demo({"company": "Acme"}, None, {"acme_data_app_next.json": {"app_name": "AIO_a", "app": {"page": page}}})
        z = zipfile.ZipFile(io.BytesIO(diagnose.build_bundle("acme", tmp)))
        whole = z.read("acme_diagnostics/demo/acme_data_app_next_page.tsx").decode()
        self.assertIn('<Query id="end" />', whole)
        self.assertNotIn("sk-ant-oat01", whole)
