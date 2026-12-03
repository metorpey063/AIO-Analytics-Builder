"""claude_credentials: the rollout's apiKeyHelper + custom headers (installs with no token in settings.json)."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import claude_credentials as cc


class HelperInstall(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.settings = Path(self.dir) / "settings.json"
        self.runs = Path(self.dir) / "runs"
        self.settings.write_text(json.dumps({
            "apiKeyHelper": f"echo tok-1; echo x >> {self.runs}",
            "env": {"ANTHROPIC_BEDROCK_BASE_URL": "https://gw.example/bedrock/",
                    "ANTHROPIC_CUSTOM_HEADERS": "X-A: 1\nX-B: two"}}))
        self.patches = [mock.patch.object(cc, "SETTINGS_FILES", [self.settings]),
                        mock.patch.dict(os.environ, {}, clear=False)]
        for p in self.patches:
            p.start()
        for k in ("ANTHROPIC_BEDROCK_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY"):
            os.environ.pop(k, None)
        cc._helper_cache.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_helper_token_used_and_cached(self):
        c = cc.resolve({})
        cc.resolve({})
        self.assertEqual((c["source"], c["token"], c["base_url"]), ("claude_code_settings", "tok-1", "https://gw.example/bedrock"))
        self.assertEqual(self.runs.read_text().count("x"), 1)
        self.assertTrue(cc.claude_code_available())

    def test_custom_headers_sent(self):
        h = cc.gateway_headers(cc.resolve({}))
        self.assertEqual(h, {"X-A": "1", "X-B": "two", "x-api-key": "tok-1", "Content-Type": "application/json"})

    def test_stored_token_beats_helper(self):
        data = json.loads(self.settings.read_text())
        data["env"]["ANTHROPIC_AUTH_TOKEN"] = "stored"
        self.settings.write_text(json.dumps(data))
        self.assertEqual(cc.resolve({})["token"], "stored")
        self.assertFalse(self.runs.exists())

    def test_failing_helper_falls_through(self):
        data = json.loads(self.settings.read_text())
        data["apiKeyHelper"] = "exit 3"
        self.settings.write_text(json.dumps(data))
        self.assertIsNone(cc.resolve({}))


if __name__ == "__main__":
    unittest.main()
