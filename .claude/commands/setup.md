# /setup — AIO Analytics Builder Setup Wizard

You are running the AIO Analytics Builder setup wizard. Your job is to guide the user through configuring their connections conversationally — asking one question at a time, testing each connection before moving on, and writing credentials to config.json. Do not dump all questions at once.

## CRITICAL: Follow this skill exactly — do not freelance

**When you encounter an error during `/setup`:**

1. **Check CLAUDE.md Known Pitfalls FIRST** — most connection/OAuth errors are already documented with exact fixes (PKCE, scope issues, cross-org errors, token rotation, etc.)
2. **Follow the steps in this skill file exactly** — the correct field names, payload formats, scope lists, and security settings are specified here. Do not deviate or guess.
3. **Check `connections.py` and `oauth_flow.py`** — these are the working implementations. If the error is in auth, the fix is likely already in those files.
4. **Only research externally if the error is genuinely new** — not documented here, not in Known Pitfalls, not matching any known pattern.

**NEVER:**
- Web-search for Salesforce OAuth troubleshooting when the answer is in this file or Known Pitfalls
- Change the scope list, callback URL, or PKCE settings unless this skill explicitly says to
- Skip steps or reorder them — the sequence matters (especially for External Client App creation)
- Tell the user to "contact Salesforce support" for issues that have documented workarounds here

## UX rule: Use buttons, not "type next"

**Never ask the user to type "next", "go", "done", or "continue".** Instead, use `AskUserQuestion` with clickable buttons after every step that requires the user to do something in a UI before proceeding. Adapt the button labels to the context:

```
AskUserQuestion(questions=[{
  question: "Step description — ready to continue?",
  header: "Step N",
  options: [
    {label: "Done", description: "I've completed this step"},
    {label: "I need help", description: "Something went wrong or I have a question"}
  ],
  multiSelect: false
}])
```

Use specific labels when they make sense — e.g. after "Create the External Client App", use `"App created"` / `"I need help"` instead of generic `"Done"` / `"Next"`.

---

## Step 0 — Connect to remote + update check

**Do this before anything else, every time.**

First, check if this is a git repo connected to the remote:

```bash
git rev-parse --is-inside-work-tree 2>/dev/null && git remote get-url origin 2>/dev/null
```

**If either fails** (not a git repo, or no remote configured), this is a ZIP download or folder copy. Auto-connect it:

```bash
git init 2>/dev/null
git remote remove origin 2>/dev/null
git remote add origin https://github.com/metorpey063/AIO-Analytics-Builder.git
git fetch origin main
git reset --hard origin/main
```

Tell the user:
> "I've connected this project to the AIO Analytics Builder repository and pulled the latest code. You're all set."

Then skip to Step 1 — the hard reset already applied the update.

**If git is set up and remote exists**, check for updates:

```bash
git fetch origin main 2>/dev/null && git rev-list HEAD..origin/main --count
```

- If the command fails (no network) — skip silently and continue.
- If the result is `0` — skip silently and continue.
- If the result is **1 or more** — apply the update automatically:

```bash
git stash push -m "pre-update-stash" -- config.json discovered_fixes.md 2>/dev/null
git reset --hard origin/main
git stash pop 2>/dev/null
```

Tell the user:
> "Updated to the latest version (`N` new commits applied). Here's what changed:"

Show: `git log HEAD~N..HEAD --oneline`

Then continue setup as normal.

---

## Step 1 — Ask about autonomous mode

Before doing anything else, ask:
> "To speed things up, I can run in autonomous mode — that means I won't pause to ask permission before running commands or reading files. Would you like that? (You can always undo it later.)"

- If **yes**: invoke the `update-config` skill with the instruction: "Add permissions to allow Bash commands, file reads, and web fetch requests without prompting, scoped to the project local settings — set allow to [\"Bash(*)\", \"Read\", \"WebFetch(*)\"]." Then confirm to the user: "Autonomous mode enabled — I'll run without interruptions from here."
- If **no**: acknowledge and continue normally. No action needed.

---

## Step 1b — Load existing config and show saved profiles

Run this to see what's already saved:

```bash
python3 -c "
from connections import load_full_config, list_profiles
full = load_full_config()
profiles = list_profiles(full)
if profiles:
    for p in profiles:
        print(f'  [{p[\"key\"]}] {p[\"label\"]} — {p[\"capabilities\"]}{\" (active)\" if p[\"active\"] else \"\"}')
else:
    print('  No saved profiles.')
print('ACTIVE:', full.get('active_profile', 'none'))
"
```

**If profiles exist**, ask the user:
> "You have these saved connections: [list them]. Would you like to use one of these, set up a new connection, or reconfigure an existing one?"

- If they choose an existing profile, set it as active and skip to Step 5 (validation).
- If they choose to reconfigure an existing profile, load it and continue from Step 2.
- If they choose a new connection, ask them to name it (e.g. "Engine Demo Org"), then continue.

**If no profiles exist**, say:
> "No connections saved yet — let's set one up. What would you like to name this connection? (e.g. 'My Demo Org', 'Engine Demo Org')"

---

## Step 2 — Ask which solution to configure

Ask the user:
> "Which solution do you want to configure?
> 1. Tableau Cloud + Pulse — publish Pulse metrics to Tableau Cloud
> 2. Tableau Next (Salesforce Data Cloud) — build Tableau Next demos
> 3. Both — needed for all output modes in /build-demo"

Record their choice. If they choose 1, skip the Salesforce steps. If they choose 2, skip the Tableau steps.

---

## Step 3 — Tableau Cloud (skip if user chose option 2 in Step 2)

Before asking for credentials, check if any existing profiles already have Tableau Cloud configured:

```bash
python3 -c "
from connections import load_full_config
import json
full = load_full_config()
profiles = full.get('profiles', {})
tableau_profiles = {k: v for k, v in profiles.items() if v.get('tableau', {}).get('server_url')}
for k, v in tableau_profiles.items():
    tc = v['tableau']
    print(f'  [{k}] {v.get(\"label\", k)} — {tc[\"server_url\"]} / {tc[\"site_name\"]}')
print('COUNT:', len(tableau_profiles))
"
```

**If existing Tableau profiles are found**, ask:
> "You already have Tableau Cloud configured in another profile ([list them]). Would you like to reuse that same Tableau Cloud connection for this profile?"

- If **yes**: copy the `tableau` section from the chosen profile into the new profile. Skip the credential questions below and go straight to the connection test.
- If **no**: continue and ask for new credentials.

**If no existing Tableau profiles**, skip the question and proceed directly to asking for credentials.

Tell the user:
> "I need a Personal Access Token (PAT) from your Tableau Cloud site. If you don't have one: sign in → click your avatar → Account Settings → Personal Access Tokens → Create new token (name it 'Claude Code') → copy the secret (shown once only)."

Ask these one at a time, waiting for each answer:
1. "What is your Tableau Cloud URL?" (e.g. `https://us-east-1.online.tableau.com/`)
2. "What is your site name?" (the slug in your URL, not the full URL)
3. "What is your PAT secret?"

Then test the connection immediately:

```bash
python3 -c "
import tableauserverclient as TSC, requests, sys
server_url = 'URL_HERE'
site_name = 'SITE_HERE'
pat_secret = 'SECRET_HERE'
try:
    auth = TSC.PersonalAccessTokenAuth('Claude Code', pat_secret, site_id=site_name)
    server = TSC.Server(server_url, use_server_version=True)
    server.auth.sign_in(auth)
    r = requests.get(server_url.rstrip('/') + '/api/-/pulse/definitions?page_size=1',
        headers={'x-tableau-auth': server.auth_token, 'Accept': 'application/json'})
    server.auth.sign_out()
    print('OK' if r.status_code == 200 else f'PULSE_FAIL:{r.status_code}')
except Exception as e:
    print(f'FAIL:{e}')
"
```

- If output is `OK`: tell the user "Tableau Cloud connected successfully" and save to config.
- If `FAIL`: tell the user what went wrong and ask them to check their credentials. Do not proceed until this passes.

---

## Step 4 — Salesforce + Data Cloud (skip if user chose option 1)

**Default: automatic setup (Step 4-Auto).** AIO deploys its own External Client Apps from a Salesforce CLI session, reads their consumer keys, waits until they're live, then finds or creates the Ingest connector. The user only logs in through the browser. Use the manual Steps 4a–4d only if 4-Auto can't run (no Salesforce CLI and the user can't install it, or the user lacks permission to deploy metadata).

### Step 4-Auto — Automatic org setup

All commands use `org_bootstrap.py`. Never hand-build ECA XML or connector payloads; the module holds the working settings.

**4-Auto.1 — Preflight**

```bash
python3 org_bootstrap.py preflight
```

If `ok` is false, the Salesforce CLI is missing. Offer to install it (`brew install sf`, or `npm install -g @salesforce/cli` when there's no Homebrew), then re-run preflight. If the user declines, use the manual Steps 4a–4d.

**4-Auto.2 — Ask what you need first.** Use `AskUserQuestion`:
- Production or sandbox org?
- Set up the Tableau Next MCP server too? (recommended; it needs the `TableauPilotMCPServerEnabled` org permission and the server activated, see 4-Auto.6)

Pick a CLI alias from the profile key (e.g. profile `acme_demo` → alias `aio-acme-demo`).

**4-Auto.3 — CLI login (browser 1 of 3)**

Before the first login, tell the user:
> "Before we start: sign out of **every other Salesforce org** in your default browser, then log into **only the org you want to build demos in**. If the browser is signed into another org, the logins fail with 'Cross-org OAuth flows are not supported'. Every browser tab that opens should land in that same org."

Use `AskUserQuestion` with options `"Signed into only the target org"` / `"I need help"`. Then:

> "Opening your browser for a one-time Salesforce CLI login."

```bash
python3 org_bootstrap.py login --alias ALIAS_HERE [--sandbox]
```

Confirm the returned `username` and `instance_url` with the user before deploying anything.

**4-Auto.4 — Deploy the apps**

```bash
python3 org_bootstrap.py apps --alias ALIAS_HERE [--no-mcp]
```

Each app comes back as `created`, `reused` or `needs_update`:
- `created` / `reused`: continue.
- `needs_update` (exit code 2): an `AIO_Analytics_Builder` or `AIO_MCP_Client` app already exists, but with settings AIO can't use (the `problems` list says which). Show the problems and ask with `AskUserQuestion`: "Update the existing app (its consumer key stays the same)" / "Use manual setup instead". If they choose update, re-run with `--update-existing`.

**4-Auto.5 — Wait, then the AIO login (browser 2 of 3)**

```bash
python3 org_bootstrap.py authorize --alias ALIAS_HERE --profile PROFILE_KEY_HERE --label "LABEL_HERE" [--no-mcp]
```

Run `wait` first (`python3 org_bootstrap.py wait --alias ALIAS_HERE`): new apps take between ~20 seconds and ~4 minutes to activate. Tell the user it's waiting. Then `authorize` opens the browser. It saves to `profiles.{key}.salesforce` everything the build needs: My Domain as `sf_login_url`, the client ID with no secret, the refresh token, `code_verifier`, the Data Cloud domain, the connector fields and `mcp_client_id`. It also makes the profile the active Salesforce connection.

If the browser shows `invalid_client_id`, the app is still reaching every login server. Wait a minute and re-run `authorize`. If it fails with "Cross-org" or "landed in a different org", the browser is signed into another org: have the user sign out of all other orgs, log into only the target org, and re-run `authorize`.

**4-Auto.6 — MCP (if chosen; browser 3 of 3)**

The org permission (`TableauPilotMCPServerEnabled`) can't be automated: ask the user to confirm it, using the text in Step 4d.1. Activating the servers is automatic. Run:

```bash
python3 org_bootstrap.py mcp --alias ALIAS_HERE
```

This activates the Tableau Next MCP servers in the org (both "Tableau Next Beta" = `tableau-next-pilot` and "Tableau Next" = `tableau-next`, the same as clicking Activate in Setup → MCP Servers), and the CRM Analytics MCP server (`crma-beta`) when the org has it, then registers `tableau-next-pilot` (and `crma-beta` if it's active) in Claude Code using the deployed MCP app's key. `crma-beta` coming back `not_available` is fine (the org has no CRM Analytics beta); don't treat it as an error. If `tableau-next-pilot` comes back `failed` with a hint, the org permission is missing; relay the hint. Tell the user to run `/mcp`, select **tableau-next-pilot** (and **crma-beta** if registered) and log in. Then verify with Step 4d.5.

Then turn on the Tableau Next features AIO's demos use:

```bash
python3 org_bootstrap.py features --alias ALIAS_HERE    # --dry-run shows what it would turn on
```

It opens Setup → Tableau Next Features in Playwright's Chromium and clicks each toggle that's off (the same 19 as the Tableau Next & Slack org: Slack collaboration, Tableau Agent and its Data Analysis / Data Alerting, the semantic model AI features, Following, Metric Insight Summary, Marketplace, Enhanced Visualization Authoring, Q&A feedback streaming, Maps, Auditing, Agentic Data Transforms, Generate Visualization), then reloads the page and confirms each one. Many are betas: turning one on accepts Salesforce's beta terms for that org. **Data Apps (Beta)** stays off on purpose: tell the user to turn it on in that Setup page if they want data apps. If it reports Tableau Next isn't on yet, the org's Data Cloud / Tableau Next setup hasn't finished: run it again later. A failure here never blocks the connection.

Skip to Step 5. Steps 4a–4d below are the manual fallback.

---

### Step 4a — External Client App (manual fallback)

Ask the user:
> "Do you already have a Salesforce External Client App set up for AIO Analytics Builder, or do you need to create one?"

**If they already have one**, skip ahead and ask:
1. "Is this a sandbox org?" (yes → use `https://test.salesforce.com`, no → use `https://login.salesforce.com`)
2. "What is your Consumer Key (Client ID)?"
3. "What is your Consumer Secret?"

**If they need to create one**, walk them through the following steps one at a time. For every value they need to type or paste, display it in a fenced code block so the copy button appears automatically. After each step, use `AskUserQuestion` with contextual buttons to let the user confirm before proceeding.

---

**Step 1 — Basic Information**

> "Let's create the External Client App. Go to Salesforce Setup → search **'App Manager'** → click **'New External Client App'** (top right). Fill in these fields:"

- **External Client App Name:**
```
AIO Analytics Builder
```
- **Contact Email:** your email
- **Distribution State:** Local

Then use `AskUserQuestion` with options: `"Done"` / `"I need help"`.

---

**Step 2 — Enable OAuth**

> "Now expand the **'API (Enable OAuth Settings)'** section and check **'Enable OAuth'**. Set the Callback URL to:"
```
http://localhost:8080/callback
```
Then use `AskUserQuestion` with options: `"Done"` / `"I need help"`.

---

**Step 3 — OAuth Scopes**

> "Under **Available OAuth Scopes**, find and move each of these to the **Selected** side (scroll to find them):"
```
Manage user data via APIs (api)
```
```
Manage Data Cloud Ingestion API data (cdp_ingest_api)
```
```
Perform SQL queries on Data Cloud data (cdp_query_api)
```
```
Perform requests at any time (refresh_token)
```
```
Access the Salesforce API Platform (sfap_api)
```
Then use `AskUserQuestion` with options: `"All scopes added"` / `"I can't find one of these"`.


---

**Step 4 — Flow Enablement**

> "Under **Flow Enablement**, check this box:"
```
Enable Authorization Code and Credentials Flow
```
Then use `AskUserQuestion` with options: `"Done"` / `"I need help"`.

---

**Step 5 — Security**

> "Under **Security**, leave **Require Proof Key for Code Exchange (PKCE)** checked — our OAuth flow supports PKCE. No changes needed here."

Then use `AskUserQuestion` with options: `"Done"` / `"I need help"`.


---

**Step 6 — Save and wait**

> "Click **Create** at the bottom. Then **wait 2–10 minutes** for Salesforce to activate the app before we continue."

Then use `AskUserQuestion` with options: `"App created — ready to continue"` / `"I need help"`.


---

**Step 7 — Get Consumer Key and Secret**

> "Now go to Setup → search **'App Manager'** → click **'External Client App Manager'** → click the app name **'AIO Analytics Builder'** (blue link) → click the **'Settings'** tab → scroll to **'OAuth Settings'** → click **'Consumer Key and Secret'** (may ask you to verify your identity). Copy the Consumer Key and paste it here."

After they paste the Consumer Key, ask for the Consumer Secret.

Also ask:
- "Is this a sandbox org?" (yes → use `https://test.salesforce.com`, no → use `https://login.salesforce.com`)

### Step 4b — OAuth browser flow

Tell the user:
> "Opening your browser now for Salesforce authorization — log in and click Allow, then come back here."

Run the OAuth flow:

```bash
python3 -c "
import sys
sys.path.insert(0, '.')
from oauth_flow import get_refresh_token
import json
try:
    tokens = get_refresh_token('CLIENT_ID_HERE', 'CLIENT_SECRET_HERE', 'LOGIN_URL_HERE')
    # IMPORTANT: tokens contains 'code_verifier' — MUST save this to config
    # PKCE-enforced orgs require it on every subsequent refresh_token grant
    print(json.dumps({
        'refresh_token': tokens['refresh_token'],
        'instance_url': tokens['instance_url'],
        'code_verifier': tokens.get('code_verifier', '')
    }))
except Exception as e:
    print(f'FAIL:{e}')
"
```

**IMPORTANT:** Save BOTH `refresh_token` AND `code_verifier` to the profile's salesforce config. The `code_verifier` is required by PKCE-enforced orgs on every refresh. Without it, the token will fail on first use.

If that succeeds, immediately test the Data Cloud token exchange using `get_sf_token` (which handles PKCE and token rotation correctly):

```bash
python3 -c "
import sys, json
sys.path.insert(0, '.')
from connections import get_sf_token, get_dc_token
# Temporarily write the profile first so get_sf_token can read it
config = {
    'salesforce': {
        'sf_login_url': 'LOGIN_URL_HERE',
        'client_id': 'CLIENT_ID_HERE',
        'client_secret': 'CLIENT_SECRET_HERE',
        'refresh_token': 'REFRESH_TOKEN_HERE',
        'code_verifier': 'CODE_VERIFIER_HERE',
    }
}
try:
    sf_token, sf_instance = get_sf_token(config)
    dc_token, dc_domain = get_dc_token(sf_token, sf_instance)
    print(json.dumps({'sf_instance': sf_instance, 'dc_domain': dc_domain}))
except Exception as e:
    print(f'FAIL:{e}')
"
```

- If successful: tell the user both connections are working and save credentials.
- If `FAIL`: diagnose based on the error and guide the user to fix it.

**Common browser auth errors and fixes:**

- **`invalid_client_id`** — The app isn't fully activated yet. Salesforce can take 2–10 minutes after creation before it accepts the Consumer Key. Wait a few minutes and try again.

- **`Cross-org OAuth flows are not supported for this external client app`** — The browser that opened is already logged into a *different* Salesforce org, and Salesforce won't allow the OAuth flow to cross org boundaries. Fix:
  1. Open your browser and sign out of all Salesforce orgs (visit `https://login.salesforce.com`, click your avatar → Log Out, and repeat for any other tabs or orgs)
  2. Log back in to the *target* org — the one where you created the External Client App
  3. Come back here and click the retry button

  > "It looks like your browser was logged into a different Salesforce org. Please sign out of all Salesforce sessions in your browser, then log back into the org where you created the AIO Analytics Builder app."

  Then use `AskUserQuestion` with options: `"Logged into the correct org — retry"` / `"I need help"`.


### Step 4c — Ingest Connector

Tell the user:
> "Looking for an existing Data Cloud Ingest API connector..."

Run:

```bash
python3 -c "
import requests, json
sf_login_url = 'LOGIN_URL_HERE'
client_id = 'CLIENT_ID_HERE'
client_secret = 'CLIENT_SECRET_HERE'
refresh_token = 'REFRESH_TOKEN_HERE'
r = requests.post(f'{sf_login_url}/services/oauth2/token',
    data={'grant_type':'refresh_token','refresh_token':refresh_token,
          'client_id':client_id,'client_secret':client_secret})
sf_token = r.json()['access_token']
sf_instance = r.json()['instance_url']
r2 = requests.get(f'{sf_instance}/services/data/v62.0/ssot/connections',
    headers={'Authorization': f'Bearer {sf_token}', 'Content-Type': 'application/json'},
    params={'connectorType': 'IngestApi', 'limit': 100})
connectors = r2.json().get('connections', [])
print(json.dumps(connectors))
"
```

- If connectors are found: show the list and ask the user which one to use.
- If none found: the connector must be created manually in the Salesforce UI. Tell the user:

> "No Ingestion API connector found. You need to create one in Salesforce Setup:
> 1. In Setup, search **"Ingestion API"** — it's under **Data Cloud → External Integrations → Ingestion API**
> 2. Click **"New"** (top right)
> 3. Enter the connector name:
> ```
> analytics_builder_demo
> ```
> 4. Complete any other required fields and save
> 5. Come back here once it's created"

After the user confirms it's created, re-run the connector lookup to get the connector ID and name, then save to config.

### Step 4d — Tableau Next MCP Server (optional, pilot)

After the ingest connector is configured, ask:
> "Would you also like to connect the **Tableau Next MCP server**? This is a pilot feature that lets Claude Code build Tableau Next demos through a governed, platform-backed API — no manual REST calls needed. It enables slim viz creation, programmatic business preferences, dashboard filters, and live Concierge testing. (Requires the `TableauPilotMCPServerEnabled` org permission.)"

- If **no**: skip to Step 5.
- If **yes**: guide through the following steps.

---

**Step 4d.1 — Enable the pilot org permission**

> "First, the org needs the `TableauPilotMCPServerEnabled` permission enabled. You can do this via BlackTab, or request it in #q-branch-xdo-license-extension-requests. Is this already enabled?"

- If **yes**: continue.
- If **no**: tell them to enable it and come back.

---

**Step 4d.2 — Activate the MCP server in the org**

> "In Salesforce Setup, search for **'MCP Servers'** (under API Catalog) → click the **Salesforce Servers** tab → find **tableau-next-pilot** → click **Activate**."

Then use `AskUserQuestion` with options: `"Activated"` / `"I can't find it"`.


---

**Step 4d.3 — Create or identify the MCP External Client App**

> "The MCP needs its own External Client App with different scopes than the one we set up for direct API access. Do you already have one set up for the MCP, or should we create a new one?"

**If they need to create one**, walk through:

> "Go to Setup → **External Client App Manager** → **New External Client App**. Fill in:"

- **App Name:**
```
Claude Code MCP Client
```
- **Contact Email:** your email

> "Expand **API (Enable OAuth Settings)**, check **Enable OAuth**, and set:"

- **Callback URL:**
```
http://localhost:8080/callback
```

> "Under **Selected OAuth Scopes**, add these two:"
```
Perform requests at any time (refresh_token, offline_access)
```
```
Access Salesforce Hosted MCP Servers (mcp_api)
```

> "Under **Security**:"
> - **Uncheck:** Require secret for Web Server Flow, Require secret for Refresh Token Flow, Enforce Refresh Token IP Allowlist
> - **Check:** Require Proof Key for Code Exchange (PKCE), Issue JSON Web Token (JWT)-based access tokens for named users

> "Click **Create**. Then go to the app's **Settings** tab → **OAuth Settings** → **Consumer Key and Secret** → copy the **Consumer Key**. Paste it here."

**If they already have one**, ask:
> "What is the Consumer Key for your MCP External Client App?"

---

**Step 4d.4 — Add the MCP to Claude Code**

Once you have the consumer key, run:

```bash
claude mcp remove tableau-next-pilot 2>/dev/null
claude mcp add tableau-next-pilot --transport http --callback-port 8080 --scope user --client-id CONSUMER_KEY_HERE https://api.salesforce.com/platform/mcp/v1/analytics/tableau-next-pilot
```

Tell the user:
> "MCP server registered. Now you need to authenticate:"
> 1. Make sure your **default browser is logged into this org** (log out of all other Salesforce orgs)
> 2. Run `/mcp` in Claude Code, select **tableau-next-pilot**, and press Enter
> 3. Authenticate in the browser tab that opens
>
> "If authentication fails, wait a few minutes for the External Client App to become active."

---

**Step 4d.5 — Test the MCP connection**

After the user authenticates, verify the connection works:

```bash
# Test by listing workspaces (will return empty array if org is new, that's fine)
```

Use the MCP tool `mcp__tableau-next-pilot__list_workspaces` with `limit: 1` to verify the connection. If it returns successfully (even with zero workspaces), the MCP is working.

- If successful: tell the user "MCP connected — Tableau Next demos can now use the MCP build path for slim viz creation, programmatic business preferences, and live Concierge testing. See MCP_BUILD_GUIDE.md for details."
- If it fails: check that the org permission is enabled, the MCP server is activated, and the ECA has the correct scopes (`mcp_api` + `refresh_token, offline_access`).

---

**MCP scope reference (for documentation):**

| Scope | Purpose | Required for |
|-------|---------|-------------|
| `api` | General Salesforce API access | Direct REST (Step 4a ECA) |
| `sfap_api` | Salesforce API Platform | Direct REST |
| `cdp_ingest_api` | Data Cloud Ingest API | Direct REST (bulk ingest) |
| `cdp_query_api` | Data Cloud Query API | Direct REST (data queries) |
| `refresh_token` | Offline token refresh | Both ECAs |
| `mcp_api` | MCP server access | MCP ECA only (Step 4d) |

The direct REST ECA (Step 4a) and the MCP ECA (Step 4d) are **separate apps** with different scopes. Both can coexist on the same org.

---

## Step 5 — Save config and validate

**If Step 4-Auto ran**, the Salesforce section is already saved. Don't use the full-profile snippet below, because it would overwrite that section. Merge only the Tableau section instead:

```bash
python3 -c "
from connections import load_full_config, save_full_config
full = load_full_config()
full['profiles']['PROFILE_KEY_HERE'].setdefault('tableau', {}).update({
    'server_url': 'URL_HERE', 'site_name': 'SITE_HERE', 'pat_name': 'Claude Code', 'pat_secret': 'SECRET_HERE'})
save_full_config(full)
print('Saved.')
"
```

Otherwise (manual setup), write the completed profile to config.json using:

```bash
python3 -c "
from connections import load_full_config, save_profile, set_active_profile
import json

full = load_full_config()
profile = {
    'label': 'LABEL_HERE',
    'tableau': {
        'server_url': 'URL_HERE',
        'site_name': 'SITE_HERE',
        'pat_name': 'Claude Code',
        'pat_secret': 'SECRET_HERE',
    },
    'salesforce': {
        'sf_login_url': 'LOGIN_URL_HERE',
        'client_id': 'CLIENT_ID_HERE',
        'client_secret': 'CLIENT_SECRET_HERE',
        'refresh_token': 'REFRESH_TOKEN_HERE',
        'code_verifier': 'CODE_VERIFIER_HERE',  # REQUIRED for PKCE orgs — save from OAuth response
        'data_cloud_domain': 'DC_DOMAIN_HERE',
        'ingestion_connector_name': 'CONNECTOR_NAME_HERE',
        'connector_sf_id': 'CONNECTOR_ID_HERE',
        'connector_uuid_name': 'CONNECTOR_UUID_HERE',
    }
}
save_profile(full, 'PROFILE_KEY_HERE', profile)
set_active_profile(full, 'PROFILE_KEY_HERE')
print('Saved.')
"
```

Then run a final validation:

```bash
python3 -c "
from connections import load_config, get_tableau_token, tableau_headers, get_sf_token, get_dc_token, sf_headers
import requests

config = load_config()
results = {}

# Tableau
try:
    tc = config['tableau']
    server, token, site_id = get_tableau_token(config)
    r = requests.get(tc['server_url'].rstrip('/') + '/api/-/pulse/definitions?page_size=1',
        headers=tableau_headers(token))
    server.auth.sign_out()
    results['tableau'] = 'OK' if r.status_code == 200 else f'FAIL:{r.status_code}'
except Exception as e:
    results['tableau'] = f'FAIL:{e}'

# Salesforce
try:
    sf_token, sf_instance = get_sf_token(config)
    dc_token, dc_domain = get_dc_token(sf_token, sf_instance)
    results['salesforce'] = f'OK — {sf_instance}'
    results['data_cloud'] = f'OK — {dc_domain}'
except Exception as e:
    results['salesforce'] = f'FAIL:{e}'
    results['data_cloud'] = 'SKIPPED'

connector = config.get('salesforce', {}).get('connector_sf_id', '')
results['connector'] = f'OK — {connector}' if connector else 'NOT SET'

for k, v in results.items():
    print(f'  {k}: {v}')
"
```

Report the results to the user clearly. If everything is OK, say:
> "All systems go! You're ready to build demos. Run /build-demo to get started."

If anything failed, diagnose the issue and guide the user to fix it before finishing.

---

## Notes

- Only ask for credentials that are relevant to the chosen mode (skip Tableau questions for Tableau Next only, skip Salesforce questions for Pulse only).
- Never show the user raw Python errors — translate them into plain English.
- If a connection test fails, do not save that section to config.json until it passes.
- config.json is gitignored — it is safe to write credentials there.
