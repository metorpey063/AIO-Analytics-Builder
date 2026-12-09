"""
org_bootstrap.py — zero-click Salesforce / Data 360 setup for AIO.

Replaces the manual External Client App (ECA) checklist in /setup. Uses a
Salesforce CLI session (no app needed) to deploy AIO's two ECAs, read their
consumer keys back, and wait until they're live. After the AIO OAuth login it
finds or creates the Data Cloud Ingest API connector.

Two ECAs are required — they can't be combined:
  - AIO_Analytics_Builder: REST + Data Cloud (api, sfap_api, cdp_query_api,
    cdp_ingest_api, refresh_token). Opaque tokens. No secret (PKCE).
  - AIO_MCP_Client: Tableau Next MCP (mcp_api, refresh_token). Needs
    named-user JWT tokens, which REST and the Data Cloud exchange reject.

CLI:
  python org_bootstrap.py preflight
  python org_bootstrap.py login     --alias aio-dev [--sandbox]
  python org_bootstrap.py apps      --alias aio-dev [--no-mcp] [--update-existing]
  python org_bootstrap.py wait      --alias aio-dev [--no-mcp]
  python org_bootstrap.py authorize --alias aio-dev --profile KEY [--label "My Org"]
  python org_bootstrap.py mcp       --alias aio-dev   # activate the MCP servers (Tableau Next + CRM Analytics) + register in Claude Code
  python org_bootstrap.py all       --alias aio-dev --profile KEY [--label ...] [--sandbox] [--no-mcp]

`authorize` runs the AIO browser login, finds/creates the Ingest connector,
tests the Data Cloud exchange, and saves everything to profiles.{KEY}.salesforce.
"""

import argparse
import json
import os
import re
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

CALLBACK_URL = "http://localhost:8080/callback"
DEFAULT_CONNECTOR = "analytics_builder_demo"
REST_SCOPES = "api sfap_api cdp_query_api cdp_ingest_api refresh_token"
MCP_SCOPES = "mcp_api refresh_token"
MCP_URL = "https://api.salesforce.com/platform/mcp/v1/analytics/tableau-next-pilot"


def crma_mcp_url(instance_url):
    """CRM Analytics MCP URL. Unlike Tableau Next's it names the org: /d/{My Domain}/ (Setup shows it)."""
    host = re.sub(r"^https?://", "", instance_url).split("/")[0]
    return f"https://api.salesforce.com/platform/mcp/v1/d/{host.replace('.my.salesforce.com', '')}/analytics/crma-beta"

APPS = {
    "rest": {
        "name": "AIO_Analytics_Builder",
        "label": "AIO Analytics Builder",
        "scopes": "Api, RefreshToken, CDPIngest, CDPQuery, SFApiPlatform",
        "jwt": False,
        "secret_optional": True,
    },
    "mcp": {
        "name": "AIO_MCP_Client",
        "label": "AIO MCP Client",
        "scopes": "RefreshToken, MCP",
        "jwt": True,
        "secret_optional": True,
    },
}

_NS = {"m": "http://soap.sforce.com/2006/04/metadata"}
_XML_HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n'
_UUID_SUFFIX = re.compile(r"_[0-9a-f]{8}_[0-9a-f]{4}_[0-9a-f]{4}_[0-9a-f]{4}_[0-9a-f]{12}$")


# ── Salesforce CLI helpers ──────────────────────────────────────────────────

_INTERCEPT_TAG = "[stdout-intercepted]"


def _json_body(text):
    """The CLI's --json object from stdout. Some CLI plugins print warnings before it
    (e.g. "AccessibilityVisionExpert: no reviewers loaded … [stdout-intercepted] {…}"),
    so scan for the first object that carries a "status" key."""
    text = (text or "").replace(_INTERCEPT_TAG, "")
    try:
        body = json.loads(text)
        if isinstance(body, dict):
            return body
    except json.JSONDecodeError:
        pass
    dec = json.JSONDecoder()
    i = (text or "").find("{")
    while i != -1:
        try:
            obj, _ = dec.raw_decode(text, i)
            if isinstance(obj, dict) and "status" in obj:
                return obj
        except json.JSONDecodeError:
            pass
        i = text.find("{", i + 1)
    return None


def cli_body(r):
    """The --json object from a finished `sf` run, wherever the CLI put it (stdout, or stderr behind
    "[stdout-intercepted]"), past any plugin warnings. None if there's none. Use this, never json.loads(r.stdout)."""
    return _json_body(r.stdout) or _json_body(r.stderr)


def cli_text(r):
    """A finished `sf` run's plain output (e.g. `sf api request rest` without --json): stdout, or stderr
    when an interceptor moved it there, with the interceptor's tag removed."""
    out = (r.stdout or "").strip() or ((r.stderr or "") if _INTERCEPT_TAG in (r.stderr or "") else "")
    return out.replace(_INTERCEPT_TAG, "").strip()


_TRANSIENT = ("fetch failed", "ECONNRESET", "ETIMEDOUT", "socket hang up")   # network blips worth one more try


def _sf(args, cwd=None, timeout=600):
    """Run an `sf` command with --json and return the parsed result (raises on failure). A network blip
    ("fetch failed") is retried up to 3 times, as revintel's CLI helper does."""
    for attempt in range(4):
        r = subprocess.run(["sf", *args, "--json"], cwd=cwd, capture_output=True, text=True, timeout=timeout)
        # Something on some machines intercepts the CLI's stdout and writes it to stderr
        # ("[stdout-intercepted] {...}"), so look in stderr when stdout has no answer
        body = cli_body(r)
        msg = (body or {}).get("message", "") if body is not None else (r.stderr or r.stdout)
        failed = body is None or body.get("status") != 0
        if failed and attempt < 3 and any(t in str(msg) for t in _TRANSIENT):
            time.sleep(5 * (attempt + 1))
            continue
        break
    if body is None:
        raise RuntimeError(f"sf {' '.join(args[:3])} failed: {(r.stderr or r.stdout)[:300]}")
    if body.get("status") != 0:
        raise RuntimeError(f"sf {' '.join(args[:3])} failed: {body.get('message', '')[:300]}")
    return body.get("result", {})


def _project_dir():
    d = Path(tempfile.mkdtemp(prefix="aio_bootstrap_"))
    (d / "sfdx-project.json").write_text(json.dumps(
        {"packageDirectories": [{"path": "force-app", "default": True}], "sourceApiVersion": "66.0"}))
    (d / "force-app" / "main" / "default").mkdir(parents=True)
    return d


# Official Salesforce CLI Mac installer (no Homebrew needed); installs to /usr/local/bin/sf
SF_PKG_URL = ("https://developer.salesforce.com/media/salesforce-cli/sf/channels/stable/sf-"
              + ("arm64" if platform.machine() == "arm64" else "x64") + ".pkg")


def preflight():
    """Check the Salesforce CLI is installed. Returns (ok, message)."""
    if not shutil.which("sf"):
        how = ("run `brew install sf`" if shutil.which("brew") else
               f"download and open {SF_PKG_URL}")
        return False, (f"Salesforce CLI not found. To install it, {how}. Then quit and relaunch "
                       "AIO Builder and re-run setup.")
    r = subprocess.run(["sf", "--version"], capture_output=True, text=True)
    return True, r.stdout.strip()


def cli_login(alias, sandbox=False):
    """Browser login through the Salesforce CLI's built-in app. Returns org info."""
    url = "https://test.salesforce.com" if sandbox else "https://login.salesforce.com"
    res = _sf(["org", "login", "web", "--alias", alias, "--instance-url", url])
    return {"alias": alias, "username": res.get("username", ""),
            "instance_url": res.get("instanceUrl", ""), "org_id": res.get("orgId", "")}


def org_info(alias):
    res = _sf(["org", "display", "--target-org", alias])
    return {"alias": alias, "username": res.get("username", ""),
            "instance_url": res.get("instanceUrl", ""), "org_id": res.get("id", "")}


# ── ECA metadata ────────────────────────────────────────────────────────────

def _eca_files(app, email, consumer_key=""):
    """Metadata files for one ECA, copied from hand-built apps known to work.
    Pass the current consumer_key when updating an existing app so the key never changes."""
    n = app["name"]
    key_line = f"    <consumerKey>{consumer_key}</consumerKey>\n" if consumer_key else ""
    b = lambda v: "true" if v else "false"
    jwt_timeout = "    <namedUserJwtSessionTimeoutType>UserSession</namedUserJwtSessionTimeoutType>\n" if app["jwt"] else ""
    return {
        f"externalClientApps/{n}.eca-meta.xml": f"""<ExternalClientApplication xmlns="http://soap.sforce.com/2006/04/metadata">
    <contactEmail>{email}</contactEmail>
    <distributionState>Local</distributionState>
    <isProtected>false</isProtected>
    <label>{app['label']}</label>
</ExternalClientApplication>""",
        f"extlClntAppOauthSettings/{n}_oauth.ecaOauth-meta.xml": f"""<ExtlClntAppOauthSettings xmlns="http://soap.sforce.com/2006/04/metadata">
    <commaSeparatedOauthScopes>{app['scopes']}</commaSeparatedOauthScopes>
    <externalClientApplication>{n}</externalClientApplication>
    <isFirstPartyAppEnabled>false</isFirstPartyAppEnabled>
    <label>{n}_oauth</label>
</ExtlClntAppOauthSettings>""",
        f"extlClntAppGlobalOauthSets/{n}_glbloauth.ecaGlblOauth-meta.xml": f"""<ExtlClntAppGlobalOauthSettings xmlns="http://soap.sforce.com/2006/04/metadata">
    <callbackUrl>{CALLBACK_URL}</callbackUrl>
{key_line}    <externalClientApplication>{n}</externalClientApplication>
    <isClientCredentialsFlowEnabled>false</isClientCredentialsFlowEnabled>
    <isCodeCredFlowEnabled>true</isCodeCredFlowEnabled>
    <isCodeCredPostOnly>false</isCodeCredPostOnly>
    <isConsumerSecretOptional>{b(app['secret_optional'])}</isConsumerSecretOptional>
    <isDeviceFlowEnabled>false</isDeviceFlowEnabled>
    <isEnforceRefreshTokenTTL>true</isEnforceRefreshTokenTTL>
    <isIntrospectAllTokens>false</isIntrospectAllTokens>
    <isNamedUserJwtEnabled>{b(app['jwt'])}</isNamedUserJwtEnabled>
    <isPkceRequired>true</isPkceRequired>
    <isRefreshTokenRotationEnabled>true</isRefreshTokenRotationEnabled>
    <isSecretRequiredForRefreshToken>false</isSecretRequiredForRefreshToken>
    <isSecretRequiredForTokenExchange>true</isSecretRequiredForTokenExchange>
    <isTokenExchangeEnabled>false</isTokenExchangeEnabled>
    <label>{n}_glbloauth</label>
    <shouldRotateConsumerKey>false</shouldRotateConsumerKey>
    <shouldRotateConsumerSecret>false</shouldRotateConsumerSecret>
</ExtlClntAppGlobalOauthSettings>""",
        f"extlClntAppOauthPolicies/{n}_oauthPlcy.ecaOauthPlcy-meta.xml": f"""<ExtlClntAppOauthConfigurablePolicies xmlns="http://soap.sforce.com/2006/04/metadata">
    <externalClientApplication>{n}</externalClientApplication>
    <ipRelaxationPolicyType>Enforce</ipRelaxationPolicyType>
    <isClientCredentialsFlowEnabled>false</isClientCredentialsFlowEnabled>
    <isGuestCodeCredFlowEnabled>false</isGuestCodeCredFlowEnabled>
    <isTokenExchangeFlowEnabled>false</isTokenExchangeFlowEnabled>
    <label>{n}_oauthPlcy</label>
{jwt_timeout}    <permittedUsersPolicyType>AllSelfAuthorized</permittedUsersPolicyType>
    <refreshTokenPolicyType>SpecificInactivity</refreshTokenPolicyType>
    <refreshTokenValidityPeriod>30</refreshTokenValidityPeriod>
    <refreshTokenValidityUnit>Days</refreshTokenValidityUnit>
    <requiredSessionLevel>STANDARD</requiredSessionLevel>
</ExtlClntAppOauthConfigurablePolicies>""",
        f"extlClntAppPolicies/{n}_plcy.ecaPlcy-meta.xml": f"""<ExtlClntAppConfigurablePolicies xmlns="http://soap.sforce.com/2006/04/metadata">
    <externalClientApplication>{n}</externalClientApplication>
    <isEnabled>true</isEnabled>
    <isOauthPluginEnabled>true</isOauthPluginEnabled>
    <label>{n}_plcy</label>
    <startPage>None</startPage>
</ExtlClntAppConfigurablePolicies>""",
    }


def _existing_apps(alias):
    res = _sf(["org", "list", "metadata", "--metadata-type", "ExternalClientApplication", "--target-org", alias])
    items = res if isinstance(res, list) else ([res] if res else [])
    return {i["fullName"] for i in items}


def _read_app(alias, name):
    """Retrieve an ECA's OAuth settings. Returns {consumer_key, scopes, settings{...}}."""
    d = _project_dir()
    try:
        _sf(["project", "retrieve", "start", "--target-org", alias,
             "--metadata", f"ExtlClntAppGlobalOauthSettings:{name}_glbloauth",
             "--metadata", f"ExtlClntAppOauthSettings:{name}_oauth"], cwd=d)
        base = d / "force-app" / "main" / "default"
        g = ET.parse(base / "extlClntAppGlobalOauthSets" / f"{name}_glbloauth.ecaGlblOauth-meta.xml").getroot()
        o = ET.parse(base / "extlClntAppOauthSettings" / f"{name}_oauth.ecaOauth-meta.xml").getroot()
        settings = {c.tag.split("}")[1]: (c.text or "") for c in g}
        scopes = {s.strip() for s in (o.findtext("m:commaSeparatedOauthScopes", "", _NS)).split(",") if s.strip()}
        return {"consumer_key": settings.get("consumerKey", ""), "scopes": scopes, "settings": settings}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _mismatches(app, found):
    """Why an existing app can't be used by AIO as-is (empty list = compatible)."""
    s, problems = found["settings"], []
    missing = {x.strip() for x in app["scopes"].split(",")} - found["scopes"]
    if missing:
        problems.append(f"missing scopes: {', '.join(sorted(missing))}")
    if s.get("callbackUrl", "").strip() != CALLBACK_URL:
        problems.append(f"callback URL is {s.get('callbackUrl') or '(none)'}")
    if s.get("isCodeCredFlowEnabled") != "true":
        problems.append("Authorization Code and Credentials Flow is off")
    if app["secret_optional"] and s.get("isConsumerSecretOptional") != "true":
        problems.append("requires a consumer secret")
    if s.get("isSecretRequiredForRefreshToken") == "true":
        problems.append("requires a secret on refresh")
    if s.get("isNamedUserJwtEnabled") != ("true" if app["jwt"] else "false"):
        problems.append("JWT access tokens " + ("off (MCP needs them)" if app["jwt"] else "on (REST rejects them)"))
    return problems


def deploy_apps(alias, include_mcp=True, update_existing=False, email=None, apps=None):
    """
    Deploy (or reuse) AIO's ECAs. Returns {kind: {name, consumer_key, status}} where
    status is "created", "reused", "updated", or "needs_update" (with "problems").
    An existing, incompatible app is only overwritten when update_existing=True.
    """
    apps = apps or APPS
    kinds = ["rest", "mcp"] if include_mcp else ["rest"]
    email = email or org_info(alias)["username"]
    existing = _existing_apps(alias)
    out, to_deploy = {}, []
    for k in kinds:
        app = apps[k]
        if app["name"] in existing:
            found = _read_app(alias, app["name"])
            problems = _mismatches(app, found)
            if not problems:
                out[k] = {"name": app["name"], "consumer_key": found["consumer_key"], "status": "reused"}
                continue
            if not update_existing:
                out[k] = {"name": app["name"], "consumer_key": found["consumer_key"],
                          "status": "needs_update", "problems": problems}
                continue
            out[k] = {"name": app["name"], "status": "updated", "keep_key": found["consumer_key"]}
        else:
            out[k] = {"name": app["name"], "status": "created"}
        to_deploy.append((k, app))

    if to_deploy:
        d = _project_dir()
        try:
            base = d / "force-app" / "main" / "default"
            for k, app in to_deploy:
                for rel, xml in _eca_files(app, email, out[k].pop("keep_key", "")).items():
                    p = base / rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(_XML_HEAD + xml + "\n")
            _sf(["project", "deploy", "start", "--target-org", alias, "--source-dir", "force-app"], cwd=d)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        for k in kinds:
            if out[k]["status"] in ("created", "updated"):
                out[k]["consumer_key"] = _read_app(alias, apps[k]["name"])["consumer_key"]
    return out


def remove_apps(alias, names):
    """Delete ECAs by name (all five components each). Only call for apps AIO created."""
    d = _project_dir()
    try:
        args = ["project", "delete", "source", "--target-org", alias, "--no-prompt"]
        for n in names:
            for t, suffix in [("ExternalClientApplication", ""), ("ExtlClntAppOauthSettings", "_oauth"),
                              ("ExtlClntAppGlobalOauthSettings", "_glbloauth"),
                              ("ExtlClntAppOauthConfigurablePolicies", "_oauthPlcy"),
                              ("ExtlClntAppConfigurablePolicies", "_plcy")]:
                args += ["--metadata", f"{t}:{n}{suffix}"]
        _sf(args, cwd=d)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def wait_until_active(my_domain, consumer_keys, timeout=900, stable=30, on_tick=None):
    """
    Poll the authorize endpoint until every key returns 302 `stable` times in a row
    (400 = not live yet; ~2s apart, so 30 = a clean minute). New apps take from ~20s
    to ~4 min, and login servers pick them up one by one, so a few early 302s aren't
    enough. Use My Domain — login.salesforce.com keeps returning 400 for longer.
    """
    start, ok = time.time(), {k: 0 for k in consumer_keys}
    while time.time() - start < timeout:
        for k in consumer_keys:
            if ok[k] >= stable:
                continue
            try:
                # A stalled connection without a timeout hung this loop forever (the outer timeout never ran)
                r = requests.get(f"{my_domain}/services/oauth2/authorize", allow_redirects=False, timeout=10, params={
                    "response_type": "code", "client_id": k, "redirect_uri": CALLBACK_URL,
                    "code_challenge": "aio_probe", "code_challenge_method": "S256"})
                live = r.status_code == 302
            except requests.exceptions.RequestException:
                live = False
            ok[k] = ok[k] + 1 if live else 0
        if all(v >= stable for v in ok.values()):
            return int(time.time() - start)
        if on_tick:
            on_tick(int(time.time() - start))
        time.sleep(2 if any(ok.values()) else 15)
    raise TimeoutError(f"Apps not active after {timeout}s — wait a few minutes and run `wait` again.")


# ── Ingest connector ────────────────────────────────────────────────────────

def connector_short_name(conn):
    """Bulk Ingest `sourceName`: the connector's UUID name without the UUID suffix."""
    return _UUID_SUFFIX.sub("", conn.get("name", "")) or conn.get("label", "")


def ensure_ingest_connector(sf_token, sf_instance, name=DEFAULT_CONNECTOR):
    """Reuse an existing Ingest API connector (name match first, else any), or create one."""
    h = {"Authorization": f"Bearer {sf_token}", "Content-Type": "application/json"}
    url = f"{sf_instance}/services/data/v62.0/ssot/connections"
    r = requests.get(url, headers=h, params={"connectorType": "IngestApi", "limit": 100})
    r.raise_for_status()
    conns = r.json().get("connections", [])
    match = next((c for c in conns if name.lower() in c.get("name", "").lower()), None) or (conns[0] if conns else None)
    created = False
    if not match:
        r = requests.post(url, headers=h, json={"label": name, "name": name, "connectorType": "IngestApi"})
        if r.status_code not in (200, 201):
            raise RuntimeError(f"Could not create Ingest connector: {r.status_code} {r.text[:300]}")
        match, created = r.json(), True
    return {"connector_sf_id": match["id"], "connector_uuid_name": match["name"],
            "ingestion_connector_name": connector_short_name(match), "created": created}


# ── Tableau Next MCP servers ────────────────────────────────────────────────

# Setup → Integrations → API Catalog → MCP Servers. The Activate button sets
# McpServerAccess.Active (Tooling API): one record per Salesforce-provided server.
MCP_SERVERS = {
    "analytics_tableau_next_pilot": "tableau-next-pilot",   # "Tableau Next Beta" in Setup — the one AIO uses
    "analytics_tableau_next": "tableau-next",               # "Tableau Next"
    "analytics_crma_beta": "crma-beta",                     # CRM Analytics (beta, read-only SAQL + asset lookup)
}
# Activated when the org has them; an org without CRM Analytics or the beta reports "not_available", not a failure
OPTIONAL_MCP_SERVERS = {"crma-beta"}
MCP_PILOT_HINT = ("Tableau Next Beta needs the TableauPilotMCPServerEnabled org permission. Request it through "
                  "BlackTab or #q-branch-xdo-license-extension-requests, then run setup again.")


def _sf_rest(alias, method, path, body=None):
    """REST call through the CLI session. Returns (status, parsed body or text)."""
    args = ["sf", "api", "request", "rest", path, "--method", method, "--target-org", alias, "--include"]
    if body is not None:
        args += ["--body", json.dumps(body)]
    elif method != "GET":
        args += ["--body", "{}"]   # the CLI rejects body-less POST/DELETE ("No 'mode' found in 'body' entry")
    r = subprocess.run(args, capture_output=True, text=True, timeout=120)
    # CLI plugins can print warnings before the status line, so search rather than match at the start.
    # Where stdout is intercepted onto stderr ("[stdout-intercepted]"), the response is in stderr.
    status_line = re.compile(r"HTTP/[\d.]+\s+(\d{3})")
    out = r.stdout or ""
    m = status_line.search(out)
    if not m and status_line.search(r.stderr or ""):
        out = r.stderr
        m = status_line.search(out)
    # --include prints the status line and headers, then the body with no blank line between.
    # The interceptor's tag can sit in front of the body, so decode the first JSON value after the headers.
    out = out.replace(_INTERCEPT_TAG, "")
    m = status_line.search(out) if m else None
    rest = out[m.end():] if m else ""
    parsed, dec = None, json.JSONDecoder()
    for b in re.finditer(r"^\s*([\[{])", rest, re.M):
        try:
            parsed = dec.raw_decode(rest, b.start(1))[0]
            break
        except json.JSONDecodeError:
            continue
    if parsed is None:
        parsed = rest.strip() if rest.strip() else {}
    return (int(m.group(1)) if m else 0), (parsed if m else (r.stderr or r.stdout)[:300])


def _api_error(body):
    if isinstance(body, list) and body and isinstance(body[0], dict):
        return body[0].get("message", str(body[0]))[:300]
    return str(body)[:300]


def _mcp_access(alias):
    q = "SELECT Id, DeveloperName, Active FROM McpServerAccess"
    status, body = _sf_rest(alias, "GET", "/services/data/v66.0/tooling/query?q=" + requests.utils.quote(q))
    if status != 200:
        raise RuntimeError(f"Couldn't read MCP server status: {_api_error(body)}")
    if not isinstance(body, dict):
        raise RuntimeError(f"Couldn't read MCP server status: unexpected reply {str(body)[:200]}")
    return {r["DeveloperName"]: r for r in body.get("records", [])}


def ensure_mcp_servers(alias):
    """
    Activate the Tableau Next MCP servers (same as clicking Activate in Setup).
    Returns {server: {"status": "already_active"|"activated"|"failed", "error"?, "hint"?}}.
    Never raises for a single server: the REST setup works without MCP.
    """
    try:
        return _ensure_mcp_servers(alias)
    except Exception as e:   # never stop setup over MCP: the REST connection works without it
        out = {label: {"status": "failed", "error": str(e)[:300]} for label in MCP_SERVERS.values()}
        out["tableau-next-pilot"]["hint"] = MCP_PILOT_HINT
        return out


def _ensure_mcp_servers(alias):
    try:
        found = _mcp_access(alias)
    except RuntimeError as e:
        return {label: {"status": "failed", "error": str(e)} for label in MCP_SERVERS.values()}
    out = {}
    for dev, label in MCP_SERVERS.items():
        rec = found.get(dev)
        if rec and rec.get("Active"):
            out[label] = {"status": "already_active"}
            continue
        if rec:
            st, body = _sf_rest(alias, "PATCH", f"/services/data/v66.0/tooling/sobjects/McpServerAccess/{rec['Id']}",
                                {"Active": True})
        else:
            st, body = _sf_rest(alias, "POST", "/services/data/v66.0/tooling/sobjects/McpServerAccess",
                                {"DeveloperName": dev, "MasterLabel": label, "Active": True})
        if st in (200, 201, 204):
            out[label] = {"status": "activated"}
        elif label in OPTIONAL_MCP_SERVERS:
            out[label] = {"status": "not_available", "error": _api_error(body)}
        else:
            out[label] = {"status": "failed", "error": _api_error(body)}
    # Trust the org, not the response code
    try:
        after = _mcp_access(alias)
        for dev, label in MCP_SERVERS.items():
            if out[label]["status"] == "activated" and not (after.get(dev) or {}).get("Active"):
                out[label] = {"status": "not_available" if label in OPTIONAL_MCP_SERVERS else "failed",
                              "error": "The org accepted the change but the server still shows inactive."}
    except RuntimeError:
        pass
    pilot = out["tableau-next-pilot"]
    if pilot["status"] == "failed":
        pilot["hint"] = MCP_PILOT_HINT
    return out


# ── Tableau Next features ───────────────────────────────────────────────────
# Setup > Tableau Next Features, as on the Tableau Next & Slack org (2026-12-08). Turned on by clicking each toggle,
# as an admin would: Session Tracing showed that a metadata deploy can flip a setting without Salesforce's setup side
# effects. Off on purpose: Org Hierarchies, Autonomous Insights, Discover Tableau Next in Object Home Pages,
# Predictive Insights, Tableau Next Thumbnails (uses credits). Data Apps (Beta) stays a manual switch while it's a beta.
TABLEAU_FEATURES = [
    "Collaborate with Slack and Tableau Next", "Tableau Agent", "Beta Connectors", "Data Analysis",
    "Tableau Agent: Data Alerting", "Semantic Model Curation (Beta)", "SDM AI Optimization (Beta)", "Semantic Built-In AI",
    "AI Semantic Description Generator (Beta)", "Tableau Following", "Metric Insight Summary",
    "Templated Data Cloud Home Org Operations Enabled", "Tableau Next Marketplace", "Enhanced Visualization Authoring UI",
    "Stream user feedback to Q&A Calibration", "Maps", "Tableau Next Auditing (Beta)", "Agentic Data Transforms (Beta)",
    "Tableau Generate Visualization"]   # the Agentforce visualization-authoring skill (not on every org's page)
TABLEAU_MANUAL = {"Data Apps (Beta)": "Turn it on in Setup > Tableau Next Features (a beta, so AIO leaves it to you)."}
TABLEAU_FEATURES_PATH = "/lightning/setup/AnalyticsSettings/home"
TABLEAU_SETUP_PATH = "/lightning/setup/EasySetup/home"           # Setup > Tableau Next Setup
_ALL_TOGGLES = TABLEAU_FEATURES + list(TABLEAU_MANUAL) + [
    "Org Hierarchies", "Autonomous Insights", "Discover Tableau Next in Object Home Pages (Beta)", "Predictive Insights",
    "Tableau Next Thumbnails"]

def _tableau_platform_on(alias):
    d = tempfile.mkdtemp(prefix="aio_tn_")
    try:
        _sf(["project", "retrieve", "start", "-o", alias, "-m", "Settings:Analytics", "--target-metadata-dir", "out",
             "--unzip", "--api-version", "68.0"], cwd=d, timeout=600)   # outside the repo: its project pins an older API
        p = next((os.path.join(r, f) for r, _, fs in os.walk(d) for f in fs if f == "Analytics.settings"), None)
        return bool(p) and "<enableTableauPlatform>true</enableTableauPlatform>" in open(p).read()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def ensure_tableau_features(alias, features=None, dry_run=False):
    """
    Turn on the Tableau Next features AIO's demos use (Setup > Tableau Next Features), by clicking each toggle in
    Playwright's bundled Chromium through a CLI login URL. Returns {feature: {"status": "already_on"|"turned_on"|
    "would_turn_on"|"failed"|"manual"|"not_found", "error"?, "hint"?}}. Never raises: setup works without them.
    """
    want = features or TABLEAU_FEATURES
    try:
        out = {}
        if not _tableau_platform_on(alias):
            if dry_run:
                return {"Enable Tableau Next": {"status": "would_turn_on"}}
            out = _enable_tableau_next(alias)
            if out["Enable Tableau Next"]["status"] != "turned_on":
                return out
        # Some toggles only appear once another is on (Data Analysis, Data Alerting and Generate Visualization under
        # Tableau Agent), and some only stick once the ones before them have: pass again while a pass changed something
        result = {}
        for _ in range(1 if dry_run else 3):
            todo = [f for f in want if result.get(f, {}).get("status") not in ("already_on", "turned_on")]
            res = _click_toggles(alias, TABLEAU_FEATURES_PATH, todo, _ALL_TOGGLES, dry_run, TABLEAU_MANUAL)
            for k, v in res.items():
                if not (result.get(k, {}).get("status") == "turned_on" and v["status"] == "already_on"):
                    result[k] = v
            if not any(v["status"] == "turned_on" for v in res.values()) or \
                    all(result.get(f, {}).get("status") in ("already_on", "turned_on") for f in want):
                break
        out.update(result)
        return out
    except Exception as e:
        return {"_all": {"status": "failed", "error": str(e)[:300]}}


def _enable_tableau_next(alias, wait=600):
    """Setup > Tableau Next Setup > Enable Tableau Next (it assigns the clicking user Tableau Next Admin and Data 360
    Architect). Needs its 'Install Data 360 Components' step done, which the org's Data Cloud setup does."""
    label = "Enable Tableau Next"
    res = _click_toggles(alias, TABLEAU_SETUP_PATH, [label], [label], False, {})
    if res.get(label, {}).get("status") == "not_found":
        res[label] = {"status": "failed", "error": "no Enable Tableau Next toggle on Setup > Tableau Next Setup",
                      "hint": "Its Install Data 360 Components step may still be running: wait for the org's Data Cloud setup."}
        return res
    if res.get(label, {}).get("status") not in ("turned_on", "already_on"):
        return res
    deadline = time.time() + wait   # the feature list only appears once the platform setting is on
    while time.time() < deadline:
        if _tableau_platform_on(alias):
            return {label: {"status": "turned_on"}}
        time.sleep(30)
    return {label: {"status": "failed", "error": f"turned on, but Tableau Next still read as off after {wait // 60} minutes",
                    "hint": "Run this again in a few minutes."}}


def _click_toggles(alias, path, want, labels, dry_run, manual):
    """Turn on Setup toggles by name on one page. labels: every toggle name on the page (so each switch is matched to
    the right row); manual: {name: hint} for toggles reported but never clicked."""
    import deps
    if not deps.browser_ready().get("ok"):
        return {"_all": {"status": "failed", "error": "Playwright's Chromium isn't installed (python3 deps.py)."}}
    from playwright.sync_api import sync_playwright
    url = _sf(["org", "open", "-o", alias, "--url-only", "--path", path])["url"]
    out = {}
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        try:
            pg = b.new_page(viewport={"width": 1500, "height": 1400})
            pg.goto(url, wait_until="domcontentloaded")
            pg.wait_for_timeout(25000)

            def switches():
                """{feature: (frame, switch)}. The names sit in shadow DOM, out of reach of an ancestor's text, so each
                name is matched to the toggle on its row: the nearest switch vertically, to its right."""
                found = {}
                for f in pg.frames:
                    sws = f.get_by_role("switch")
                    boxes = [(sws.nth(i), sws.nth(i).bounding_box()) for i in range(sws.count())]
                    boxes = [(el, bx) for el, bx in boxes if bx]
                    if not boxes:
                        continue
                    for label in labels:
                        t = f.get_by_text(label, exact=True)
                        if not t.count():
                            continue
                        tb = t.first.bounding_box()
                        if not tb:
                            continue
                        ty = tb["y"] + tb["height"] / 2
                        right = [(abs(bx["y"] + bx["height"] / 2 - ty), el) for el, bx in boxes if bx["x"] > tb["x"]]
                        if right:
                            dist, el = min(right, key=lambda r: r[0])
                            if dist < 40:
                                found[label] = (f, el)
                return found

            found = switches()
            for label, hint in manual.items():
                if label in found:
                    on = found[label][1].is_checked()
                    out[label] = {"status": "already_on"} if on else {"status": "manual", "hint": hint}
            for label in want:
                if label not in found:
                    out[label] = {"status": "not_found", "error": "not on this org's Setup page"}
                    continue
                f, el = found[label]
                if el.is_checked():
                    out[label] = {"status": "already_on"}
                    continue
                if dry_run:
                    out[label] = {"status": "would_turn_on"}
                    continue
                try:
                    # the real <input> sits under Lightning's styled toggle, so click the toggle drawn beside it
                    faux = el.locator("xpath=following-sibling::*[1]")
                    (faux.first if faux.count() else el).click(timeout=10000)
                    pg.wait_for_timeout(2500)
                    for name in ("Enable", "Turn On", "Accept", "Confirm", "OK", "Save"):   # a terms or confirm dialog
                        btn = f.get_by_role("button", name=name, exact=True)
                        if btn.count() and btn.first.is_visible():
                            btn.first.click(timeout=5000)
                            pg.wait_for_timeout(2500)
                            break
                    pg.wait_for_timeout(3000)
                    out[label] = {"status": "turned_on"}
                except Exception as e:
                    out[label] = {"status": "failed", "error": str(e)[:200]}
            if not dry_run and any(v["status"] == "turned_on" for v in out.values()):
                pg.reload(wait_until="domcontentloaded")   # trust the page after a reload, not the click
                pg.wait_for_timeout(25000)
                found = switches()
                for label, v in out.items():
                    if v["status"] == "turned_on" and not (label in found and found[label][1].is_checked()):
                        out[label] = {"status": "failed", "error": "clicked, but it still shows off after a reload"}
        finally:
            b.close()
    return out


# ── AIO login + profile save ────────────────────────────────────────────────

def authorize_and_save(profile_key, my_domain, rest_key, mcp_key="", label=None, alias=""):
    """
    AIO browser login with the REST app (no secret), Data Cloud check, connector, and
    profile save. Returns the saved salesforce dict (without tokens) for display.
    """
    from oauth_flow import get_refresh_token
    from connections import get_dc_token, load_full_config, save_full_config, set_active_connection, _EMPTY_PROFILE
    import copy

    tokens = get_refresh_token(rest_key, "", my_domain, scopes=REST_SCOPES)
    sf_token, sf_instance = tokens["access_token"], tokens["instance_url"]
    if alias:
        cli_org = org_info(alias)["org_id"][:15]
        oauth_org = tokens.get("id", "").split("/id/")[-1].split("/")[0][:15]
        if cli_org and oauth_org and cli_org != oauth_org:
            raise RuntimeError(
                f"The AIO login landed in a different org ({oauth_org}) than the CLI login ({cli_org}). "
                "Sign out of all other Salesforce orgs in your browser, log into only the target org, and retry.")
    dc_token, dc_domain = get_dc_token(sf_token, sf_instance)
    conn = ensure_ingest_connector(sf_token, sf_instance)

    full = load_full_config()
    profile = full.get("profiles", {}).get(profile_key) or copy.deepcopy(_EMPTY_PROFILE)
    if label:
        profile["label"] = label
    sf = profile.setdefault("salesforce", {})
    sf.update({
        "sf_login_url": my_domain,
        "client_id": rest_key,
        "client_secret": "",
        "refresh_token": tokens["refresh_token"],
        "code_verifier": tokens.get("code_verifier", ""),
        "data_cloud_domain": dc_domain,
        "connector_sf_id": conn["connector_sf_id"],
        "connector_uuid_name": conn["connector_uuid_name"],
        "ingestion_connector_name": conn["ingestion_connector_name"],
        "sf_cli_alias": alias,
    })
    if mcp_key:
        sf["mcp_client_id"] = mcp_key
        sf["mcp_client_secret"] = ""
    sf.pop("pkce_refresh_mode", None)
    profile["_token_cache"] = {"access_token": sf_token, "instance_url": sf_instance,
                               "expires_at": time.time() + 7200}
    full.setdefault("profiles", {})[profile_key] = profile
    save_full_config(full)
    set_active_connection(load_full_config(), "salesforce", profile_key)

    return {"instance_url": sf_instance, "data_cloud_domain": dc_domain, "connector": conn,
            "client_id": rest_key, "mcp_client_id": mcp_key}


def register_claude_mcp(mcp_key, crma_instance_url=None):
    """
    Point Claude Code's MCP servers at the MCP app (user still runs /mcp to log in): tableau-next-pilot,
    plus crma-beta when crma_instance_url is given (its URL is per org, so it follows the latest setup).
    """
    if not shutil.which("claude"):
        return False, "Claude Code CLI not found — skipping MCP registration."
    servers = [("tableau-next-pilot", MCP_URL)]
    if crma_instance_url:
        servers.append(("crma-beta", crma_mcp_url(crma_instance_url)))
    msgs, ok = [], True
    for name, url in servers:
        subprocess.run(["claude", "mcp", "remove", name, "--scope", "user"], capture_output=True)
        r = subprocess.run(["claude", "mcp", "add", name, "--transport", "http",
                            "--callback-port", "8080", "--scope", "user", "--client-id", mcp_key, url],
                           capture_output=True, text=True)
        ok = ok and r.returncode == 0
        msgs.append((r.stdout or r.stderr).strip())
    return ok, "\n".join(msgs)


# ── CLI ─────────────────────────────────────────────────────────────────────

def _print(obj):
    print(json.dumps(obj, indent=2))


def main():
    sys.path.insert(0, str(Path(__file__).parent))
    p = argparse.ArgumentParser(description="Zero-click Salesforce org setup for AIO")
    p.add_argument("command", choices=["preflight", "login", "apps", "wait", "authorize", "mcp", "features", "all"])
    p.add_argument("--dry-run", action="store_true", help="features: show what would be turned on")
    p.add_argument("--alias", default="aio-org")
    p.add_argument("--profile", help="config.json profile key to save into")
    p.add_argument("--label", help="display label for a new profile")
    p.add_argument("--sandbox", action="store_true")
    p.add_argument("--no-mcp", action="store_true")
    p.add_argument("--update-existing", action="store_true",
                   help="overwrite an existing AIO app whose settings AIO can't use")
    a = p.parse_args()

    if a.command == "preflight":
        ok, msg = preflight()
        _print({"ok": ok, "message": msg})
        sys.exit(0 if ok else 1)

    if a.command in ("login", "all"):
        print("Sign out of every other Salesforce org in your default browser first, then log into only the org you want to build in. A browser signed into another org causes 'Cross-org OAuth flows are not supported' errors.", flush=True)
        info = cli_login(a.alias, a.sandbox)
        _print({"step": "login", **info})
        if a.command == "login":
            return

    if a.command == "features":
        _print({"step": "tableau_features", "features": ensure_tableau_features(a.alias, dry_run=a.dry_run)})
        return

    info = org_info(a.alias)
    my_domain = info["instance_url"]

    if a.command in ("apps", "all"):
        apps = deploy_apps(a.alias, include_mcp=not a.no_mcp, update_existing=a.update_existing)
        _print({"step": "apps", "apps": apps})
        if any(v["status"] == "needs_update" for v in apps.values()):
            print("\nAn existing AIO app has settings AIO can't use. Re-run with --update-existing to fix it.")
            sys.exit(2)
        if a.command == "apps":
            return

    apps = deploy_apps(a.alias, include_mcp=not a.no_mcp) if a.command != "all" else apps
    keys = [v["consumer_key"] for v in apps.values()]

    if a.command in ("wait", "all"):
        secs = wait_until_active(my_domain, keys, on_tick=lambda s: print(f"  waiting for apps to go live... {s}s", flush=True))
        _print({"step": "wait", "active_after_seconds": secs})
        if a.command == "wait":
            return

    if a.command in ("authorize", "all"):
        if not a.profile:
            sys.exit("--profile is required for authorize")
        print("Opening browser for the AIO login — log in and click Allow.", flush=True)
        saved = authorize_and_save(a.profile, my_domain, apps["rest"]["consumer_key"],
                                   apps.get("mcp", {}).get("consumer_key", ""), a.label, a.alias)
        _print({"step": "authorize", **saved})

    if a.command in ("mcp", "all") and "mcp" in apps:
        servers = ensure_mcp_servers(a.alias)
        _print({"step": "mcp_servers", "servers": servers})
        crma = servers.get("crma-beta", {}).get("status") in ("already_active", "activated")
        ok, msg = register_claude_mcp(apps["mcp"]["consumer_key"], my_domain if crma else None)
        _print({"step": "tableau_features", "features": ensure_tableau_features(a.alias)})
        _print({"step": "mcp", "ok": ok, "message": msg,
                "next": "Run /mcp in Claude Code, select tableau-next-pilot" + (" and crma-beta" if crma else "")
                        + ", and log in."})


if __name__ == "__main__":
    main()
