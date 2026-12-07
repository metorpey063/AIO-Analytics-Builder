"""A rotated MCP refresh token is saved under the connection it belongs to, never the active one.

Seen 2026-11-16: MCPClient saved AIO Dev's rotated MCP token under the active connection (Tableau
Next & Slack). AIO Dev kept a retired token (invalid_grant on its next build) and Tableau Next &
Slack got another org's token (app_not_found). No org or network needed:
python3 -m unittest tests.test_mcp_token_owner -v
"""
import json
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

import connections  # noqa: E402
import mcp_client  # noqa: E402


def _profile(login, cid, mcp_cid, mcp_rt):
    return {"salesforce": {"sf_login_url": login, "client_id": cid, "refresh_token": "rest-" + cid,
                           "mcp_client_id": mcp_cid, "mcp_refresh_token": mcp_rt}}


class McpTokenSavedUnderItsOwnConnection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = Path(tmp.name) / "config.json"
        p = mock.patch.object(connections, "CONFIG_FILE", str(self.cfg))
        p.start()
        self.addCleanup(p.stop)
        connections.save_full_config({
            "active_salesforce": "active", "active_tableau_cloud": "active",
            "profiles": {"active": _profile("https://active.example", "cid-a", "mcp-a", "mrt-a"),
                         "other": _profile("https://other.example", "cid-b", "mcp-b", "mrt-b")}})

    def refresh(self, rotated):
        def fake_post(url, data=None, **kw):
            resp = mock.Mock(status_code=200, text="")
            resp.json.return_value = {"access_token": "at", **({"refresh_token": rotated} if rotated else {})}
            return resp
        return fake_post

    def saved(self):
        return {k: p["salesforce"]["mcp_refresh_token"] for k, p in json.loads(self.cfg.read_text())["profiles"].items()}

    def test_rotated_token_goes_to_its_own_connection(self):
        client = mcp_client.MCPClient(connections.load_config("other"))
        with mock.patch.object(mcp_client.requests, "post", side_effect=self.refresh("mrt-b2")):
            client.authenticate()
        self.assertEqual(self.saved(), {"active": "mrt-a", "other": "mrt-b2"})
        self.assertEqual(client.sf["mcp_refresh_token"], "mrt-b2")

    def test_active_connection_still_works(self):
        client = mcp_client.MCPClient(connections.load_config("active"))
        with mock.patch.object(mcp_client.requests, "post", side_effect=self.refresh("mrt-a2")):
            client.authenticate()
        self.assertEqual(self.saved(), {"active": "mrt-a2", "other": "mrt-b"})

    def test_rest_token_rotating_meanwhile_does_not_lose_it(self):
        config = connections.load_config("other")
        full = connections.load_full_config()          # the REST login rotates during the build
        full["profiles"]["other"]["salesforce"]["refresh_token"] = "rest-rotated"
        connections.save_full_config(full)
        with mock.patch.object(mcp_client.requests, "post", side_effect=self.refresh("mrt-b2")):
            mcp_client.MCPClient(config).authenticate()
        self.assertEqual(self.saved()["other"], "mrt-b2")

    def test_no_rotation_keeps_the_refresh_tokens(self):
        with mock.patch.object(mcp_client.requests, "post", side_effect=self.refresh(None)):
            mcp_client.MCPClient(connections.load_config("other")).authenticate()
        self.assertEqual(self.saved(), {"active": "mrt-a", "other": "mrt-b"})

    def test_unknown_token_is_not_saved_anywhere(self):
        config = {"salesforce": {"sf_login_url": "https://x.example", "client_id": "c",
                                 "mcp_client_id": "mcp-b", "mcp_refresh_token": "not-saved"}}
        before = self.cfg.read_text()
        with mock.patch.object(mcp_client.requests, "post", side_effect=self.refresh("mrt-new")):
            mcp_client.MCPClient(config).authenticate()
        self.assertEqual(self.cfg.read_text(), before)


if __name__ == "__main__":
    unittest.main()


class ConcurrentRefreshIsRetried(McpTokenSavedUnderItsOwnConnection):
    """400 concurrent_request (Brad, 2026-12-07) is waited out, using the token saved by then."""

    def test_concurrent_request_then_success(self):
        seen = []
        def fake_post(url, data=None, **kw):
            seen.append(data["refresh_token"])
            if len(seen) == 1:
                # another process refreshes meanwhile and rotates the token
                full = connections.load_full_config()
                full["profiles"]["other"]["salesforce"]["mcp_refresh_token"] = "mrt-b-other"
                connections.save_full_config(full)
                return mock.Mock(status_code=400, text='{"error":"concurrent_request"}')
            resp = mock.Mock(status_code=200, text="")
            resp.json.return_value = {"access_token": "at", "refresh_token": "mrt-b3"}
            return resp
        client = mcp_client.MCPClient(connections.load_config("other"))
        with mock.patch.object(mcp_client.requests, "post", side_effect=fake_post), \
                mock.patch.object(mcp_client.time, "sleep"):
            self.assertEqual(client.authenticate(), "at")
        self.assertEqual(seen, ["mrt-b", "mrt-b-other"])
        self.assertEqual(self.saved(), {"active": "mrt-a", "other": "mrt-b3"})

    def test_other_errors_are_not_retried(self):
        post = mock.Mock(return_value=mock.Mock(status_code=400, text='{"error":"invalid_grant"}'))
        with mock.patch.object(mcp_client.requests, "post", post), mock.patch.object(mcp_client.time, "sleep"):
            with self.assertRaises(RuntimeError):
                mcp_client.MCPClient(connections.load_config("other")).authenticate()
        self.assertEqual(post.call_count, 1)

    def test_gives_up_after_the_retries(self):
        post = mock.Mock(return_value=mock.Mock(status_code=400, text='{"error":"concurrent_request"}'))
        with mock.patch.object(mcp_client.requests, "post", post), mock.patch.object(mcp_client.time, "sleep"):
            with self.assertRaises(RuntimeError):
                mcp_client.MCPClient(connections.load_config("other")).authenticate()
        self.assertEqual(post.call_count, 5)


class RefreshNeverHoldsTheConfigLock(McpTokenSavedUnderItsOwnConnection):
    """A stalled token call held config.json.lock 12+ minutes (2026-12-07 spike): the request runs outside it."""

    def test_lock_is_free_during_the_request_and_a_timeout_is_retried(self):
        import fcntl
        calls = []
        def fake_post(url, data=None, **kw):
            with open(str(self.cfg) + ".lock", "a") as fh:   # another process can take the lock meanwhile
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(kw.get("timeout"), mcp_client.TOKEN_TIMEOUT)
            calls.append(1)
            if len(calls) == 1:
                raise mcp_client.requests.exceptions.Timeout("read timed out")
            resp = mock.Mock(status_code=200, text="")
            resp.json.return_value = {"access_token": "at"}
            return resp
        with mock.patch.object(mcp_client.requests, "post", side_effect=fake_post), \
                mock.patch.object(mcp_client.time, "sleep"):
            self.assertEqual(mcp_client.MCPClient(connections.load_config("other")).authenticate(), "at")
        self.assertEqual(len(calls), 2)



def _jwt(exp):
    import base64
    body = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJSUzI1NiJ9.{body}.sig"


class AccessTokenIsReused(McpTokenSavedUnderItsOwnConnection):
    """An MCP access token is kept on its connection and reused until it expires; a 401 logs in afresh."""

    def test_second_client_reuses_the_token(self):
        import time
        tok = _jwt(time.time() + 3600)
        def fake_post(url, data=None, **kw):
            resp = mock.Mock(status_code=200, text="")
            resp.json.return_value = {"access_token": tok}
            return resp
        post = mock.Mock(side_effect=fake_post)
        with mock.patch.object(mcp_client.requests, "post", post):
            mcp_client.MCPClient(connections.load_config("other")).authenticate()
            self.assertEqual(mcp_client.MCPClient(connections.load_config("other")).authenticate(), tok)
        self.assertEqual(post.call_count, 1)   # one refresh for two clients

    def test_expired_token_is_refreshed(self):
        import time
        full = connections.load_full_config()
        mcp_client.cache_access(full["profiles"]["other"], _jwt(time.time() + 60))   # under the 2-minute margin
        connections.save_full_config(full)
        with mock.patch.object(mcp_client.requests, "post", side_effect=self.refresh(None)) as post:
            self.assertEqual(mcp_client.MCPClient(connections.load_config("other")).authenticate(), "at")
        self.assertEqual(post.call_count, 1)

    def test_401_drops_the_token_and_retries_once(self):
        import time
        stale = _jwt(time.time() + 3600)
        full = connections.load_full_config()
        mcp_client.cache_access(full["profiles"]["other"], stale)
        connections.save_full_config(full)
        seen = []
        def fake_post(url, data=None, headers=None, json=None, **kw):
            if url.endswith("/oauth2/token"):
                resp = mock.Mock(status_code=200, text="")
                resp.json.return_value = {"access_token": "fresh"}
                return resp
            seen.append(headers["Authorization"])
            ok = headers["Authorization"] == "Bearer fresh"
            return mock.Mock(status_code=200 if ok else 401, text="", headers={"Content-Type": "application/json"},
                             json=mock.Mock(return_value={"result": {"tools": []}}))
        client = mcp_client.MCPClient(connections.load_config("other"))
        client.session_id = "s"
        with mock.patch.object(mcp_client.requests, "post", side_effect=fake_post):
            self.assertEqual(client.list_tools(), {"tools": []})
        self.assertEqual(seen, [f"Bearer {stale}", "Bearer fresh"])
        cache = json.loads(self.cfg.read_text())["profiles"]["other"]["_mcp_token_cache"]
        self.assertEqual(cache["access_token"], "fresh")
