"""
AIO Analytics Builder — MCP HTTP Client
Directly calls the Tableau Next MCP server over Streamable HTTP transport.
Authenticates with the MCP ECA OAuth credentials (mcp_api scope).
"""

import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import aio_http as requests  # noqa: E402  (requests with a default timeout; lives in the project root)

MCP_ENDPOINT = "https://api.salesforce.com/platform/mcp/v1/analytics/tableau-next-pilot"
TOKEN_TIMEOUT = (15, 60)            # a token call answers in a second or two; a stalled one is retried
_REFRESH_LOCK = threading.Lock()    # one MCP refresh at a time in this process


def access_expiry(token):
    """When an MCP access token expires: the `exp` of the named-user JWT, else 30 minutes from now."""
    import base64
    try:
        part = token.split(".")[1]
        exp = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("exp")
        if exp:
            return float(exp)
    except Exception:
        pass
    return time.time() + 1800


def cache_access(profile, token):
    """Keep an MCP access token on its connection (`_mcp_token_cache`, like the REST `_token_cache`), so a new
    MCPClient reuses it instead of refreshing. Brad's 26-minute data app build refreshed twice, and the second
    refresh failed (concurrent_request)."""
    profile["_mcp_token_cache"] = {"access_token": token, "expires_at": access_expiry(token)}


class MCPClient:
    """Lightweight MCP client that communicates directly with the Tableau Next MCP server."""

    def __init__(self, config=None):
        from connections import load_config
        self.config = config or load_config()
        self.sf = self.config.get("salesforce", {})
        self.mcp_client_id = self.sf.get("mcp_client_id", "")
        self.mcp_client_secret = self.sf.get("mcp_client_secret", "")
        self.sf_login_url = self.sf.get("sf_login_url", "https://login.salesforce.com")
        self.access_token = None
        self.session_id = None

    @property
    def available(self):
        """Check if MCP credentials are configured."""
        return bool(self.mcp_client_id)

    def authenticate(self):
        """Get an OAuth access token using the MCP ECA credentials."""
        if not self.mcp_client_id:
            raise RuntimeError("MCP client_id not configured. Set up the MCP ECA in Setup.")

        # Use the MCP-specific refresh token (from separate OAuth flow)
        refresh_token = self.sf.get("mcp_refresh_token", "")
        if not refresh_token:
            raise RuntimeError("No MCP refresh token. Click 'Authorize MCP' in Setup to authenticate.")

        # Salesforce refuses a refresh while another one on the same token is in flight (400
        # concurrent_request; Brad 2026-12-07, after a 26-minute redesign, at the publish step). This
        # process's refreshes queue on a thread lock; one from another process is waited out and retried
        # with whatever token the connection holds by then (the other refresh may have rotated it).
        # Never hold config_lock() over the request: a token call that stalled held it 12+ minutes and
        # would have stopped every other AIO process from saving config.
        owner, refresh_token = self._current_refresh_token(None, refresh_token)
        cached = self._cached_access(owner)
        if cached:
            self.access_token, self._owner = cached, owner
            return cached
        r, err = None, ""
        for wait in (2, 4, 8, 15, 0):
            with _REFRESH_LOCK:
                owner, refresh_token = self._current_refresh_token(owner, refresh_token)
                try:
                    r, err = self._refresh(refresh_token), ""
                except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                    r, err = None, f"no answer from {self.sf_login_url} ({type(e).__name__})"
                if r is not None and r.status_code == 200:
                    self._save_rotated(r.json(), refresh_token, owner)
                    break
            busy = r is None or (r.status_code == 400 and "concurrent_request" in r.text)
            if not busy or not wait:
                break
            print(f"  MCP login: {err or 'Salesforce is busy with another refresh of this login'}; "
                  f"retrying in {wait}s", flush=True)
            time.sleep(wait)

        if r is None or (r.status_code == 400 and "concurrent_request" in r.text):
            # Seen on two orgs 2026-12-07: Salesforce held MCP refreshes for minutes while the REST login
            # answered at once. A new MCP login (a new refresh token) gets around a stuck one.
            raise RuntimeError(f"MCP auth failed: {err or 'concurrent_request'}. Salesforce kept this connection's MCP "
                               "login busy through every retry. Try again in a few minutes; if it keeps happening, "
                               "click Authorize MCP for this connection on Connections")
        if r.status_code != 200:
            raise RuntimeError(f"MCP auth failed: {r.status_code} {r.text[:300]}")
        return self.access_token

    def _refresh(self, refresh_token):
        data = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": self.mcp_client_id,
        }

        # Try without code_verifier first (works for most ECAs)
        r = requests.post(f"{self.sf_login_url}/services/oauth2/token", data=data, timeout=TOKEN_TIMEOUT)

        # If that fails with "invalid code verifier", retry WITH the verifier (PKCE-enforced ECAs)
        if r.status_code != 200 and "code verifier" in r.text.lower() and self.sf.get("mcp_code_verifier"):
            data["code_verifier"] = self.sf["mcp_code_verifier"]
            r = requests.post(f"{self.sf_login_url}/services/oauth2/token", data=data, timeout=TOKEN_TIMEOUT)
        return r

    def _cached_access(self, owner):
        """The connection's saved MCP access token while it has 2+ minutes left (not after a 401)."""
        if not owner or getattr(self, "_skip_cache", False):
            return None
        try:
            from connections import load_full_config
            c = load_full_config().get("profiles", {}).get(owner, {}).get("_mcp_token_cache") or {}
        except Exception:
            return None
        return c.get("access_token") if c.get("access_token") and time.time() < c.get("expires_at", 0) - 120 else None

    def _drop_cached_access(self):
        """The server refused the token (401): forget it here and on the connection, and log in afresh."""
        bad, self.access_token, self._skip_cache = self.access_token, None, True
        owner = getattr(self, "_owner", None)
        if not owner:
            return
        try:
            from connections import config_lock, load_full_config, save_full_config
            with config_lock():
                full = load_full_config()
                prof = full.get("profiles", {}).get(owner, {})
                if (prof.get("_mcp_token_cache") or {}).get("access_token") == bad:
                    prof.pop("_mcp_token_cache", None)
                    save_full_config(full)
        except Exception:
            pass

    def _post(self, msg):
        """POST one MCP message; a 401 (the token expired or was revoked) logs in afresh and sends it once more."""
        for attempt in (1, 2):
            headers = self._headers()
            if self.session_id:
                headers["Mcp-Session-Id"] = self.session_id
            r = requests.post(MCP_ENDPOINT, headers=headers, json=msg)
            if r.status_code != 401 or attempt == 2:
                return r
            self._drop_cached_access()

    def _current_refresh_token(self, owner, refresh_token):
        """The connection that owns this MCP login and its refresh token as saved now. The owner is
        matched by app ID + token the first time, then kept, so a token rotated by another process
        is still found under it."""
        try:
            from connections import load_full_config
            profiles = load_full_config().get("profiles", {})
        except Exception:
            return owner, refresh_token
        if owner is None:
            owners = [k for k, p in profiles.items()
                      if p.get("salesforce", {}).get("mcp_client_id") == self.mcp_client_id
                      and p.get("salesforce", {}).get("mcp_refresh_token") == refresh_token]
            owner = owners[0] if len(owners) == 1 else None
        saved = profiles.get(owner, {}).get("salesforce", {}).get("mcp_refresh_token") if owner else None
        return owner, saved or refresh_token

    def _save_rotated(self, body, refresh_token, owner):
        self.access_token, self._owner, self._skip_cache = body["access_token"], owner, False

        # Save a rotated refresh token under the connection that owns the one just used. Saving it
        # under the active connection left this one with a retired token (invalid_grant on its next
        # build) and gave the active connection another org's token (app_not_found).
        new_refresh = body.get("refresh_token")
        self.sf["mcp_refresh_token"] = new_refresh or refresh_token
        if owner:
            try:
                from connections import config_lock, load_full_config, save_full_config
                with config_lock():
                    full = load_full_config()
                    if new_refresh and new_refresh != refresh_token:
                        full["profiles"][owner]["salesforce"]["mcp_refresh_token"] = new_refresh
                    cache_access(full["profiles"][owner], body["access_token"])
                    save_full_config(full)
            except Exception:
                pass

    def _headers(self):
        """Build request headers with auth token."""
        if not self.access_token:
            self.authenticate()
        return {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }

    def initialize(self):
        """Send MCP initialize handshake."""
        msg = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "aio-web-ui", "version": "2.3.0"},
            },
        }
        self.session_id = None
        r = self._post(msg)
        if r.status_code != 200:
            raise RuntimeError(f"MCP initialize failed: {r.status_code} {r.text[:300]}")

        result = self._parse_response(r)
        self.session_id = r.headers.get("Mcp-Session-Id", "")

        # Send required initialized notification
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

        return result

    def call_tool(self, tool_name, arguments):
        """Call an MCP tool and return the result."""
        if not self.session_id:
            self.initialize()

        msg = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments,
            },
        }

        r = self._post(msg)
        if r.status_code != 200:
            raise RuntimeError(f"MCP tool call failed: {r.status_code} {r.text[:300]}")

        return self._parse_response(r)

    def _parse_response(self, response):
        """Parse MCP response — handles both JSON and SSE formats."""
        content_type = response.headers.get("Content-Type", "")

        if "text/event-stream" in content_type:
            # SSE response — parse events
            result = None
            for line in response.text.splitlines():
                if line.startswith("data: "):
                    try:
                        data = json.loads(line[6:])
                        if "result" in data:
                            result = data["result"]
                        elif "error" in data:
                            raise RuntimeError(f"MCP error: {data['error']}")
                    except json.JSONDecodeError:
                        pass
            return result
        else:
            # Direct JSON response
            body = response.json()
            if "result" in body:
                return body["result"]
            elif "error" in body:
                raise RuntimeError(f"MCP error: {body['error']}")
            return body

    def list_tools(self):
        """List available MCP tools."""
        if not self.session_id:
            self.initialize()

        msg = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "tools/list",
            "params": {},
        }

        return self._parse_response(self._post(msg))

    # ----- Convenience methods for common operations -----

    def create_visualization(self, **kwargs):
        return self.call_tool("create_visualization", kwargs)

    def create_dashboard(self, **kwargs):
        return self.call_tool("create_dashboard", kwargs)

    def edit_dashboard(self, **kwargs):
        return self.call_tool("edit_dashboard", kwargs)

    def create_semantic_model(self, **kwargs):
        return self.call_tool("create_semantic_model", kwargs)

    def update_semantic_model(self, **kwargs):
        return self.call_tool("update_semantic_model", kwargs)

    def add_semantic_model_metric(self, **kwargs):
        return self.call_tool("add_semantic_model_metric", kwargs)

    def create_workspace(self, **kwargs):
        return self.call_tool("create_workspace", kwargs)

    def add_workspace_asset(self, **kwargs):
        return self.call_tool("add_workspace_asset", kwargs)

    def list_workspaces(self):
        return self.call_tool("list_workspaces", {})

    def get_semantic_model(self, **kwargs):
        return self.call_tool("get_semantic_model", kwargs)

    def generate_business_preference(self, **kwargs):
        return self.call_tool("generate_business_preference", kwargs)

    def analyze_data(self, **kwargs):
        return self.call_tool("analyze_data", kwargs)

    def update_business_preferences(self, model_api, preferences_text):
        return self.call_tool("update_semantic_model_business_preferences", {
            "modelApiNameOrId": model_api,
            "businessPreferences": preferences_text,
        })

    def update_measure(self, model_api, do_api, meas_api, **kwargs):
        kwargs.update({"modelApiNameOrId": model_api, "dataObjectNameOrId": do_api,
                       "measurementNameOrId": meas_api, "apiName": meas_api})
        return self.call_tool("update_semantic_model_measure", kwargs)

    def update_dimension(self, model_api, do_api, dim_api, **kwargs):
        kwargs.update({"modelApiNameOrId": model_api, "dataObjectNameOrId": do_api,
                       "dimensionNameOrId": dim_api, "apiName": dim_api})
        return self.call_tool("update_semantic_model_dimension", kwargs)

    def list_semantic_models(self, **kwargs):
        return self.call_tool("list_semantic_models", kwargs)

    def update_calculated_measure(self, model_api, clc_api, body):
        return self.call_tool("update_semantic_model_calculated_measure", {
            "modelApiNameOrId": model_api,
            "calculatedMeasurementNameOrId": clc_api,
            "body": body,
        })

    def update_calculated_dimension(self, model_api, cld_api, body):
        return self.call_tool("update_semantic_model_calculated_dimension", {
            "modelApiNameOrId": model_api,
            "calculatedDimensionNameOrId": cld_api,
            "body": body,
        })

    def update_metric(self, model_api, mtc_api, **kwargs):
        kwargs.update({"modelApiNameOrId": model_api, "metricNameOrId": mtc_api})
        return self.call_tool("update_semantic_model_metric", kwargs)


def test_mcp_connection(config=None):
    """Quick test — try to list workspaces via MCP."""
    try:
        client = MCPClient(config)
        if not client.available:
            return {"ok": False, "error": "MCP client_id not configured"}

        client.authenticate()
        client.initialize()
        result = client.list_workspaces()
        return {"ok": True, "workspaces": result}
    except Exception as e:
        return {"ok": False, "error": str(e)}


if __name__ == "__main__":
    result = test_mcp_connection()
    print(json.dumps(result, indent=2, default=str))
