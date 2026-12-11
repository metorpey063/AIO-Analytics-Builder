"""Waits that scale with data size, so a 250k-row build isn't cut off by the 50k-row defaults."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web-ui"))
import builder


class LargeBuildWaits(unittest.TestCase):
    def test_pulse_index_wait_grows_with_rows(self):
        self.assertEqual(builder.pulse_index_wait(10_000), 30)
        self.assertEqual(builder.pulse_index_wait(50_000), 30)
        self.assertEqual(builder.pulse_index_wait(224_640), 30 + 30 * 3)

    def test_ingest_budget_grows_past_100k(self):
        base = builder.INGEST_WAIT_SECONDS
        self.assertEqual(builder.ingest_wait_budget(None), base)
        self.assertEqual(builder.ingest_wait_budget(100_000), base)
        self.assertEqual(builder.ingest_wait_budget(250_000), base + 15 * 60)


if __name__ == "__main__":
    unittest.main()


class DeployedName(unittest.TestCase):
    """The server renames a data app (AIO_legal_ma -> AIO_legal_m_<hash>) and scaffolds the page under that name."""

    def test_page_and_spec_use_the_deployed_name(self):
        from dataapps import next as N
        calls = []

        class Client:
            def call_tool(self, tool, args):
                calls.append((tool, args))
                if tool == "create_data_app":
                    return {"structuredContent": {"dataApp": {"appId": "da_1", "revision": 1,
                                                              "name": "AIO_legal_m_41e7dace9c6f751e036d2982"}}}
                return {"structuredContent": {"dataApp": {"revision": 2}}}

        cp = {"app_name": "AIO_legal_ma", "sdm": "S"}
        N.write_draft(Client(), cp, {"label": "L", "description": "d", "spec": {"data": {}}, "page": "x"})
        ops = calls[-1][1]["operations"]
        self.assertEqual(cp["deployed_name"], "AIO_legal_m_41e7dace9c6f751e036d2982")
        self.assertEqual(ops[1]["path"], "src/pages/AIO_legal_m_41e7dace9c6f751e036d2982.tsx")
        self.assertIn('"name": "AIO_legal_m_41e7dace9c6f751e036d2982"', ops[0]["content"])
        self.assertEqual(N.dashboard_name({"app_name": "A"}), "A")
